"""A session moved to another tenant from the server (#481) — the company switcher of a person
who works in several, asked by a use case while the client only ever refreshes on its own.

What has to hold: every token of the session, the one the client already has included, works in the
new tenant from the next call on, on every replica, and stays there through refreshes that name no
tenant; only to a tenant the subject is a member of, only a live session of the subject, and
otherwise nothing changes; the roles and permissions of the old tenant stay in it; where the
session stands is the same whoever asks — a verifier, a refresh, the list of sessions, a sign-out
of one tenant; a refresh at the same time loses neither the switch nor a change of what the
session holds.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import fakeredis
import pytest

from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.data_layer.store.adapters.redis import RedisKeyValue
from sincpro_framework.plugins.auth import Credentials, Identity
from sincpro_framework.plugins.auth.accounts import (
    IssuedTokens,
    RefreshTokenReused,
    SessionAttributes,
    SignedOut,
    TenantSwitched,
    TokenIssuer,
    WhenReused,
)
from sincpro_framework.plugins.auth.accounts.adapters.refresh_tokens import (
    InMemoryRefreshTokens,
    KeyValueRefreshTokens,
)
from sincpro_framework.plugins.auth.accounts.adapters.session_attributes import (
    InMemorySessionAttributes,
    KeyValueSessionAttributes,
)
from sincpro_framework.plugins.auth.accounts.adapters.signing_keys import SigningKeys
from sincpro_framework.plugins.auth.common.adapters.revocations import (
    InMemoryRevocations,
    KeyValueRevocations,
)
from sincpro_framework.plugins.auth.common.domain import exceptions
from sincpro_framework.plugins.auth.common.domain.resolver import IdentityResolver
from sincpro_framework.plugins.auth.server.adapters.jwt_provider import JwtProvider
from sincpro_framework.test_environment.unit import ManualClock, SessionAttributesContract
from tests.plugins.auth.test_session_tenants_and_logout import Members, Recorder, refresh_of

SECRET = "a token secret of thirty-two bytes!"
ANA = Identity.user("user:ana", tenant="acme")
OF_ANA = {"user:ana": ["acme", "globex"]}


def issuer(**options: Any) -> TokenIssuer:
    """A `TokenIssuer` in memory — every piece replaceable."""
    return TokenIssuer(
        "https://erp.sincpro.bo",
        audience="erp",
        keys=SigningKeys.hmac({"2026-12": SECRET}),
        **{
            "refresh_tokens": InMemoryRefreshTokens(),
            "revocations": InMemoryRevocations(),
            "session_attributes": InMemorySessionAttributes(),
            "memberships": Members(OF_ANA),
            **options,
        },
    )


def caller(verifier: TokenIssuer, tokens: IssuedTokens) -> Identity:
    """Who calls with the access token of `tokens`, as a service verifying it sees them."""
    found = JwtProvider.for_token_issuer(verifier).authenticate(
        Credentials(
            transport="http",
            headers={"authorization": f"Bearer {tokens.access_token.get_secret_value()}"},
        )
    )
    assert found is not None
    return found


# --- the switch -----------------------------------------------------------------------------


def test_the_token_the_client_already_has_works_in_the_new_tenant():
    tokens = issuer()
    signed_in = tokens.issue(ANA)

    tokens.switch_tenant(signed_in.session, "user:ana", "globex")

    now = caller(tokens, signed_in)
    assert now.tenant == now.claims["tenant"] == "globex"
    assert now.session == signed_in.session


def test_a_client_that_refreshes_and_names_no_tenant_stays_in_the_new_one():
    tokens = issuer()
    signed_in = tokens.issue(ANA)
    tokens.switch_tenant(signed_in.session, "user:ana", "globex")

    once = tokens.refresh(refresh_of(signed_in))
    twice = tokens.refresh(refresh_of(once))

    assert caller(tokens, once).tenant == caller(tokens, twice).tenant == "globex"


def test_every_token_of_the_session_moves_together():
    """Two chats of one connector: two access tokens alive, one session, one tenant."""
    tokens = issuer()
    one_chat = tokens.issue(ANA)
    other_chat = tokens.refresh(refresh_of(one_chat))

    tokens.switch_tenant(one_chat.session, "user:ana", "globex")

    assert caller(tokens, one_chat).tenant == caller(tokens, other_chat).tenant == "globex"


def test_another_session_of_the_same_subject_stays_where_it_was():
    tokens = issuer()
    phone, laptop = tokens.issue(ANA), tokens.issue(ANA)

    tokens.switch_tenant(phone.session, "user:ana", "globex")

    assert caller(tokens, laptop).tenant == "acme"


def test_a_replica_that_shares_the_store_sees_the_switch_at_once():
    server = fakeredis.FakeServer()

    def replica() -> TokenIssuer:
        store = RedisKeyValue(fakeredis.FakeRedis(server=server))
        return issuer(
            refresh_tokens=KeyValueRefreshTokens(store),
            revocations=KeyValueRevocations(store),
            session_attributes=KeyValueSessionAttributes(store),
        )

    here, there = replica(), replica()
    signed_in = here.issue(ANA)
    here.switch_tenant(signed_in.session, "user:ana", "globex")

    assert caller(there, signed_in).tenant == "globex"
    assert caller(here, there.refresh(refresh_of(signed_in))).tenant == "globex"


def test_the_switch_is_told_once_and_to_the_same_tenant_is_none():
    told = Recorder()
    tokens = issuer(publisher=told)
    signed_in = tokens.issue(ANA)

    tokens.switch_tenant(signed_in.session, "user:ana", "acme")
    assert told.of(TenantSwitched) == []
    tokens.switch_tenant(signed_in.session, "user:ana", "globex")
    tokens.switch_tenant(signed_in.session, "user:ana", "globex")
    tokens.refresh(refresh_of(signed_in))

    [event] = told.of(TenantSwitched)
    assert (event.entity_id, event.previous, event.tenant, event.session) == (
        "user:ana",
        "acme",
        "globex",
        signed_in.session,
    )


def test_a_client_that_does_name_a_tenant_moves_from_where_the_session_is():
    told = Recorder()
    tokens = issuer(publisher=told)
    signed_in = tokens.issue(ANA)
    tokens.switch_tenant(signed_in.session, "user:ana", "globex")

    back = tokens.refresh(refresh_of(signed_in), tenant="acme")

    assert caller(tokens, back).tenant == caller(tokens, signed_in).tenant == "acme"
    assert [(one.previous, one.tenant) for one in told.of(TenantSwitched)] == [
        ("acme", "globex"),
        ("globex", "acme"),
    ]


# --- refused --------------------------------------------------------------------------------


def test_a_tenant_the_subject_is_no_member_of_is_refused_and_nothing_changes():
    tokens = issuer()
    signed_in = tokens.issue(ANA)

    with pytest.raises(exceptions.PermissionDenied, match="no member of initech"):
        tokens.switch_tenant(signed_in.session, "user:ana", "initech")

    assert caller(tokens, signed_in).tenant == "acme"


def end_it(tokens: TokenIssuer, session: str) -> None:
    tokens.revoke_session(session, "user:ana")


def end_them_all(tokens: TokenIssuer, session: str) -> None:
    tokens.revoke_subject("user:ana")


def end_it_at_the_identity_provider(tokens: TokenIssuer, session: str) -> None:
    """What a back-channel logout writes: the revocation alone."""
    assert tokens.revocations is not None
    tokens.revocations.revoke_session(session, tokens._now() + timedelta(hours=1))


@pytest.mark.parametrize("end", [end_it, end_them_all, end_it_at_the_identity_provider])
def test_a_session_that_ended_is_refused_and_never_opened_again(end):
    tokens = issuer()
    signed_in = tokens.issue(ANA)
    end(tokens, signed_in.session)

    with pytest.raises(exceptions.Unauthenticated):
        tokens.switch_tenant(signed_in.session, "user:ana", "globex")
    with pytest.raises(exceptions.Unauthenticated):
        caller(tokens, signed_in)


def test_the_session_of_someone_else_is_not_moved():
    tokens = issuer(memberships=Members({**OF_ANA, "user:eve": ["globex"]}))
    signed_in = tokens.issue(ANA)

    with pytest.raises(exceptions.Unauthenticated):
        tokens.switch_tenant(signed_in.session, "user:eve", "globex")

    assert caller(tokens, signed_in).tenant == "acme"


@pytest.mark.parametrize("missing", ["memberships", "session_attributes", "refresh_tokens"])
def test_what_the_switch_needs_is_said_by_name(missing: str):
    tokens = issuer(**{missing: None})
    signed_in = tokens.issue(ANA)

    with pytest.raises(exceptions.ProgrammingError, match=f"{missing}="):
        tokens.switch_tenant(signed_in.session, "user:ana", "globex")


# --- what the old tenant gave stays in it ---------------------------------------------------


def test_the_roles_of_the_sign_in_hold_only_in_its_own_tenant():
    tokens = issuer()
    signed_in = tokens.issue(Identity.user("user:ana", tenant="acme", roles={"admin"}))
    assert caller(tokens, signed_in).roles == {"admin"}

    tokens.switch_tenant(signed_in.session, "user:ana", "globex")

    assert caller(tokens, signed_in).roles == frozenset()
    assert caller(tokens, tokens.refresh(refresh_of(signed_in))).roles == frozenset()


class PermissionsPerTenant(IdentityResolver):
    """What ana may do is the tenant's to say."""

    def resolve(self, identity: Identity) -> Identity:
        granted = {"acme": {"sales.approve"}, "globex": {"sales.read"}}
        return identity.model_copy(
            update={"permissions": frozenset(granted.get(identity.tenant or "", ()))}
        )


def test_embedded_permissions_are_the_new_tenants_even_in_the_token_of_the_old_one():
    tokens = issuer(embed_permissions=True, resolvers=[PermissionsPerTenant()])
    signed_in = tokens.issue(ANA)
    assert caller(tokens, signed_in).permissions == {"sales.approve"}

    tokens.switch_tenant(signed_in.session, "user:ana", "globex")

    assert caller(tokens, signed_in).permissions == {"sales.read"}


def test_a_verifier_that_resolves_nothing_takes_no_permission_of_the_old_tenant():
    tokens = issuer(embed_permissions=True, resolvers=[PermissionsPerTenant()])
    signed_in = tokens.issue(ANA)
    tokens.switch_tenant(signed_in.session, "user:ana", "globex")

    verifier = JwtProvider.for_token_issuer(tokens, resolvers=[])
    found = verifier.authenticate(
        Credentials(
            transport="http",
            headers={"authorization": f"Bearer {signed_in.access_token.get_secret_value()}"},
        )
    )

    assert found is not None and found.permissions == frozenset()


class CredentialOfTheTenant(IdentityResolver):
    """The project's own: the credential of the system the person works in."""

    def resolve(self, identity: Identity) -> Identity:
        credentials = identity.claims["credentials"]
        return identity.model_copy(
            update={"claims": {**identity.claims, "credential": credentials[identity.tenant]}}
        )


def test_a_resolver_of_the_project_reads_the_credential_of_the_new_tenant():
    """One sign-in, several systems, each with a credential of its own — no token carries any."""
    tokens = issuer(resolvers=[CredentialOfTheTenant()])
    signed_in = tokens.issue(
        ANA.model_copy(
            update={"claims": {"credentials": {"acme": "key-acme", "globex": "key-globex"}}}
        )
    )
    assert caller(tokens, signed_in).claims["credential"] == "key-acme"

    tokens.switch_tenant(signed_in.session, "user:ana", "globex")

    assert caller(tokens, signed_in).claims["credential"] == "key-globex"


# --- where the session stands, whoever asks -------------------------------------------------


def test_the_list_of_sessions_and_a_sign_out_of_one_tenant_follow_the_switch():
    told = Recorder()
    tokens = issuer(publisher=told)
    moved, stays = tokens.issue(ANA), tokens.issue(ANA)
    tokens.switch_tenant(moved.session, "user:ana", "globex")

    assert {one.session: one.tenant for one in tokens.sessions_of("user:ana")} == {
        moved.session: "globex",
        stays.session: "acme",
    }
    tokens.revoke_subject("user:ana", tenant="globex")

    with pytest.raises(exceptions.Unauthenticated):
        caller(tokens, moved)
    assert caller(tokens, stays).tenant == "acme"
    [signed_out] = told.of(SignedOut)
    assert (signed_out.session, signed_out.tenant) == (moved.session, "globex")


def test_a_refused_token_tells_the_tenant_the_session_worked_in():
    told = Recorder()
    tokens = issuer(
        publisher=told,
        when_reused=WhenReused.REVOKE_SESSION,
        reuse_grace=timedelta(seconds=-1),
    )
    signed_in = tokens.issue(ANA)
    tokens.refresh(refresh_of(signed_in))
    tokens.switch_tenant(signed_in.session, "user:ana", "globex")

    with pytest.raises(exceptions.Unauthenticated, match="reused"):
        tokens.refresh(refresh_of(signed_in))

    [reused] = told.of(RefreshTokenReused)
    assert (reused.tenant, reused.session_revoked) == ("globex", True)


# --- at the same time as a refresh ----------------------------------------------------------


class RefreshTokensInterrupted(InMemoryRefreshTokens):
    """Runs `meanwhile` once, between what a refresh read and what it writes."""

    meanwhile: Any = None

    def rotate(self, digest, successor, at):
        run, self.meanwhile = self.meanwhile, None
        if run is not None:
            run()
        return super().rotate(digest, successor, at)


def test_a_switch_during_a_refresh_is_not_lost():
    racing = RefreshTokensInterrupted()
    tokens = issuer(refresh_tokens=racing)
    signed_in = tokens.issue(ANA)
    racing.meanwhile = lambda: tokens.switch_tenant(signed_in.session, "user:ana", "globex")

    refreshed = tokens.refresh(refresh_of(signed_in))

    assert caller(tokens, refreshed).tenant == "globex"
    assert caller(tokens, tokens.refresh(refresh_of(refreshed))).tenant == "globex"


def test_a_change_of_what_the_session_holds_during_a_refresh_is_not_lost():
    racing = RefreshTokensInterrupted()
    tokens = issuer(refresh_tokens=racing)
    signed_in = tokens.issue(ANA.model_copy(update={"claims": {"plan": "free", "seat": 4}}))
    racing.meanwhile = lambda: tokens.update_session(
        signed_in.session, "user:ana", {"plan": "pro"}
    )

    refreshed = tokens.refresh(refresh_of(signed_in))

    claims = caller(tokens, refreshed).claims
    assert (claims["plan"], claims["seat"]) == ("pro", 4)


def test_a_session_ended_during_a_refresh_is_not_opened_again():
    racing = RefreshTokensInterrupted()
    attributes = InMemorySessionAttributes()
    tokens = issuer(refresh_tokens=racing, session_attributes=attributes)
    signed_in = tokens.issue(ANA)
    racing.meanwhile = lambda: tokens.revoke_session(signed_in.session, "user:ana")

    with pytest.raises(exceptions.Unauthenticated):
        tokens.refresh(refresh_of(signed_in))
    assert attributes.find(signed_in.session) is None


class AttributesInterrupted(InMemorySessionAttributes):
    """Runs `meanwhile` once, just before a change is written."""

    meanwhile: Any = None

    def update(self, session, change, ttl):
        run, self.meanwhile = self.meanwhile, None
        if run is not None:
            run()
        return super().update(session, change, ttl)


def test_a_switch_never_shortens_what_a_refresh_at_the_same_time_extended():
    clock = ManualClock(datetime(2026, 12, 17, tzinfo=UTC))
    attributes = AttributesInterrupted(now=clock.now)
    tokens = issuer(
        clock=lambda: clock.now().timestamp(),
        refresh_tokens=InMemoryRefreshTokens(now=clock.now),
        revocations=InMemoryRevocations(now=clock.now),
        session_attributes=attributes,
        idle_ttl=timedelta(days=14),
        session_ttl=None,
    )
    signed_in = tokens.issue(ANA)
    clock.advance(days=10)
    refreshed: list[IssuedTokens] = []
    attributes.meanwhile = lambda: refreshed.append(tokens.refresh(refresh_of(signed_in)))
    tokens.switch_tenant(signed_in.session, "user:ana", "globex")

    clock.advance(days=13)  # past the end of the token the switch read, not of the new one
    assert caller(tokens, tokens.refresh(refresh_of(refreshed[0]))).tenant == "globex"


class StoreThatLosesARace(InMemoryKeyValue):
    """A store whose renewal compares, and loses to another writer once."""

    def touch(self, key, ttl):
        return False


def test_a_refresh_whose_renewal_lost_a_race_is_no_ended_session():
    tokens = issuer(session_attributes=KeyValueSessionAttributes(StoreThatLosesARace()))
    signed_in = tokens.issue(ANA)

    assert caller(tokens, tokens.refresh(refresh_of(signed_in))).tenant == "acme"


# --- what a session holds, changed ----------------------------------------------------------


def test_what_a_session_holds_is_changed_from_the_next_call_on():
    tokens = issuer()
    signed_in = tokens.issue(ANA.model_copy(update={"claims": {"plan": "free", "seat": 4}}))

    tokens.update_session(signed_in.session, "user:ana", {"plan": "pro"})

    claims = caller(tokens, signed_in).claims
    assert (claims["plan"], claims["seat"]) == ("pro", 4)


def test_changing_what_it_holds_and_switching_keep_out_of_each_others_way():
    tokens = issuer()
    signed_in = tokens.issue(ANA)
    tokens.switch_tenant(signed_in.session, "user:ana", "globex")
    tokens.update_session(signed_in.session, "user:ana", {"plan": "pro"})

    now = caller(tokens, signed_in)
    assert (now.tenant, now.claims["plan"]) == ("globex", "pro")
    assert not [name for name in now.claims if name.startswith("sincpro:")]


def test_what_an_ended_session_held_is_not_written_again():
    tokens = issuer()
    signed_in = tokens.issue(ANA)
    tokens.revoke_session(signed_in.session, "user:ana")

    with pytest.raises(exceptions.Unauthenticated):
        tokens.update_session(signed_in.session, "user:ana", {"plan": "pro"})


class TestKeyValueSessionAttributesOnRedis(SessionAttributesContract):
    def make_store(self) -> SessionAttributes:
        return KeyValueSessionAttributes(RedisKeyValue(fakeredis.FakeRedis()))
