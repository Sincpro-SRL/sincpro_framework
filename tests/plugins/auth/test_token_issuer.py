"""The tokens a service that manages its own accounts hands out: a short access token its own
provider accepts, an opaque refresh token rotated on every use, a logout and "sign out
everywhere" holding at once, and other services verifying with the JWKS. What a refresh token used
again gets is in `test_open_sessions.py`.
"""

import json
import threading
from datetime import UTC, datetime, timedelta

import fakeredis
import pytest

from sincpro_framework import BoundedContext, DataTransferObject, Feature
from sincpro_framework.context.adapters.stores import KeyValueContexts
from sincpro_framework.data_layer.store import StoreUnavailable
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.data_layer.store.adapters.redis import RedisKeyValue
from sincpro_framework.plugins.auth import (
    AccessControl,
    Assurance,
    Credentials,
    Identity,
    IdentityKind,
    TrustedIssuer,
    security,
)
from sincpro_framework.plugins.auth.accounts import (
    IssuedTokens,
    RefreshRecord,
    RefreshTokens,
    SignedOut,
    TokenIssuer,
)
from sincpro_framework.plugins.auth.accounts.adapters.refresh_tokens import (
    InMemoryRefreshTokens,
    KeyValueRefreshTokens,
)
from sincpro_framework.plugins.auth.accounts.adapters.signing_keys import SigningKeys
from sincpro_framework.plugins.auth.common.adapters.jose_keys import PrivateKey
from sincpro_framework.plugins.auth.common.adapters.public_keys import PublicKeys
from sincpro_framework.plugins.auth.common.adapters.revocations import (
    InMemoryRevocations,
    KeyValueRevocations,
)
from sincpro_framework.plugins.auth.common.domain import exceptions
from sincpro_framework.plugins.auth.common.infrastructure import jws
from sincpro_framework.plugins.auth.common.infrastructure.digests import digest
from sincpro_framework.plugins.auth.grants import GrantCatalog, Grants, Role
from sincpro_framework.plugins.auth.server.adapters.jwt_provider import JwtProvider
from sincpro_framework.test_environment.unit.contracts.refresh_tokens import (
    RefreshTokensContract,
)

SECRET = "a token secret of thirty-two bytes!"


class Clock:
    def __init__(self) -> None:
        self.now = 1_900_000_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, by: timedelta) -> None:
        self.now += by.total_seconds()


def issuer(
    clock: Clock | None = None, issuer_class: type[TokenIssuer] = TokenIssuer, **options
) -> TokenIssuer:
    clock = clock or Clock()
    moment = lambda: datetime.fromtimestamp(clock.now, UTC)  # noqa: E731 — the test's clock
    stores = {
        "refresh_tokens": InMemoryRefreshTokens(now=moment),
        "revocations": InMemoryRevocations(now=moment),
    }
    return issuer_class(
        "https://example.com",
        audience="portal",
        keys=SigningKeys.hmac({"2026-09": SECRET}),
        clock=clock,
        **{**stores, **options},
    )


def refresh_of(tokens: IssuedTokens) -> str:
    assert tokens.refresh_token is not None
    return tokens.refresh_token.get_secret_value()


def bearer(tokens) -> Credentials:
    return Credentials(
        transport="http",
        headers={"authorization": f"Bearer {tokens.access_token.get_secret_value()}"},
    )


ANA = Identity.user("user:ana", tenant="acme", roles={"member"})


def test_what_the_issuer_signs_its_provider_reads_as_the_same_person() -> None:
    clock = Clock()
    sessions = issuer(clock)
    tokens = sessions.issue(
        ANA, scopes={"dues"}, assurance=Assurance(methods=frozenset({"pwd"}))
    )
    identity = JwtProvider.for_token_issuer(sessions).authenticate(bearer(tokens))
    assert identity is not None
    assert (identity.subject, identity.kind, identity.tenant) == (
        "user:ana",
        IdentityKind.USER,
        "acme",
    )
    assert identity.roles == {"member"} and identity.scopes == {"dues"}
    assert identity.session == tokens.session and identity.assurance.methods == {"pwd"}
    answer = tokens.answer()
    assert answer["token_type"] == "Bearer" and answer["expires_in"] == 600
    assert answer["refresh_token"].startswith("rt_")
    shown = repr(tokens)
    assert answer["refresh_token"] not in shown
    assert tokens.access_token.get_secret_value() not in shown


def test_a_refresh_rotates_the_token_and_continues_the_session() -> None:
    sessions = issuer()
    first = sessions.issue(ANA)
    second = sessions.refresh(refresh_of(first))
    assert second.session == first.session and second.refresh_token != first.refresh_token
    assert JwtProvider.for_token_issuer(sessions).authenticate(bearer(second)) is not None


def test_two_tabs_refreshing_at_once_both_stay_signed_in_on_one_session() -> None:
    clock = Clock()
    sessions = issuer(clock)
    first = sessions.issue(ANA)
    spent = refresh_of(first)
    one_tab = sessions.refresh(spent)
    clock.now += 5
    other_tab = sessions.refresh(spent)
    assert one_tab.session == other_tab.session == first.session
    assert sessions.refresh(refresh_of(one_tab)) and sessions.refresh(refresh_of(other_tab))
    assert [one.session for one in sessions.sessions_of(ANA.subject)] == [first.session]


def test_racing_refreshes_with_one_token_all_get_a_pair_of_its_session() -> None:
    sessions = issuer()
    first = sessions.issue(ANA)
    spent, session = refresh_of(first), first.session
    barrier = threading.Barrier(16)
    outcomes: list[bool] = []

    def refresh() -> None:
        barrier.wait()
        outcomes.append(sessions.refresh(spent).session == session)

    threads = [threading.Thread(target=refresh) for _ in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert outcomes == [True] * 16


def test_a_change_of_signing_keys_signs_nobody_out() -> None:
    """From a shared secret to a key it publishes, and then to another algorithm."""
    secret, stored = SigningKeys.hmac({"2026-09": SECRET}), InMemoryRefreshTokens()
    rsa = SigningKeys.private({"2026-12": PrivateKey.generate("RS256").pem()}, "RS256")
    ed = SigningKeys.private({"2027-03": PrivateKey.generate("EdDSA").pem()}, "EdDSA")
    clock = Clock()

    def signing_with(keys: SigningKeys) -> TokenIssuer:
        return TokenIssuer(
            "https://example.com", "portal", keys=keys, refresh_tokens=stored, clock=clock
        )

    at_first = signing_with(secret)
    signed_in = at_first.issue(Identity.user("user:ana"))
    moved = signing_with(rsa.accepting(secret))
    provider = JwtProvider.for_token_issuer(moved)
    assert provider.authenticate(bearer(signed_in)) is not None
    renewed = moved.refresh(refresh_of(signed_in))
    assert provider.authenticate(bearer(renewed)) is not None
    assert [one["kid"] for one in moved.jwks()["keys"]] == ["2026-12"]  # never the secret
    last = signing_with(ed.accepting(rsa.accepting(secret)))
    accepted = JwtProvider.for_token_issuer(last)
    for one in (signed_in, renewed, last.issue(Identity.user("user:ana"))):
        assert accepted.authenticate(bearer(one)) is not None
    assert [one["kid"] for one in last.jwks()["keys"]] == ["2027-03", "2026-12"]
    with pytest.raises(exceptions.Unauthenticated, match="RS256, not accepted"):
        JwtProvider.for_token_issuer(at_first).authenticate(bearer(renewed))


def test_a_logout_refuses_the_access_token_at_once() -> None:
    sessions = issuer()
    tokens, other = sessions.issue(ANA), sessions.issue(ANA)
    sessions.revoke(tokens.access_token.get_secret_value())
    with pytest.raises(exceptions.Unauthenticated, match="session revoked"):
        JwtProvider.for_token_issuer(sessions).authenticate(bearer(tokens))
    assert JwtProvider.for_token_issuer(sessions).authenticate(bearer(other)) is not None
    sessions.revoke(refresh_of(other))
    with pytest.raises(exceptions.Unauthenticated):
        JwtProvider.for_token_issuer(sessions).authenticate(bearer(other))


def test_a_refresh_token_issued_to_one_client_is_refused_to_another_and_left_unused() -> None:
    sessions = issuer()
    tokens = sessions.issue(ANA, client="portal-web")
    with pytest.raises(exceptions.Unauthenticated, match="another client"):
        sessions.refresh(refresh_of(tokens), client="reports")
    assert sessions.refresh(refresh_of(tokens), client="portal-web").session == tokens.session


def test_a_client_revoking_another_clients_tokens_leaves_them_alone() -> None:
    sessions = issuer()
    tokens = sessions.issue(ANA, client="portal-web")
    sessions.revoke(tokens.access_token.get_secret_value(), client="reports")
    sessions.revoke(refresh_of(tokens), client="reports")
    assert JwtProvider.for_token_issuer(sessions).authenticate(bearer(tokens)) is not None
    assert sessions.refresh(refresh_of(tokens)).session == tokens.session


def test_an_audience_asked_for_is_in_the_access_token_and_every_refresh_carries_it() -> None:
    sessions = issuer()
    tokens = sessions.issue(ANA, audience="https://reports.example.com")
    assert jws.parse(tokens.access_token.get_secret_value()).claims["aud"] == (
        "https://reports.example.com"
    )
    renewed = sessions.refresh(refresh_of(tokens))
    assert jws.parse(renewed.access_token.get_secret_value()).claims["aud"] == (
        "https://reports.example.com"
    )
    own = sessions.issue(ANA)
    assert jws.parse(own.access_token.get_secret_value()).claims["aud"] == "portal"


class Audit:
    def __init__(self) -> None:
        self.events: list[object] = []

    def publish(self, event: object, /) -> None:
        self.events.append(event)


def test_a_session_revoked_by_its_id_refuses_its_tokens_and_is_announced() -> None:
    audit = Audit()
    sessions = issuer(publisher=audit)
    tokens, other = sessions.issue(ANA), sessions.issue(ANA)
    sessions.revoke_session(tokens.session, ANA.subject)
    with pytest.raises(exceptions.Unauthenticated, match="session revoked"):
        JwtProvider.for_token_issuer(sessions).authenticate(bearer(tokens))
    with pytest.raises(exceptions.Unauthenticated, match="session revoked"):
        sessions.refresh(refresh_of(tokens))
    assert [one.session for one in sessions.sessions_of(ANA.subject)] == [other.session]
    signed_out = [one for one in audit.events if isinstance(one, SignedOut)]
    assert [(one.entity_id, one.session) for one in signed_out] == [
        (ANA.subject, tokens.session)
    ]
    with pytest.raises(exceptions.ProgrammingError, match="needs revocations="):
        issuer(refresh_tokens=None, revocations=None).revoke_session(tokens.session)


def test_a_refresh_token_in_memory_is_gone_once_its_session_ends() -> None:
    """Stored with its session's lifetime: the store in memory never grows with every session."""
    clock = Clock()
    moment = lambda: datetime.fromtimestamp(clock.now, UTC)  # noqa: E731 — the test's clock
    refresh_tokens = InMemoryRefreshTokens(now=moment)
    sessions = issuer(clock, refresh_tokens=refresh_tokens)
    tokens = sessions.issue(ANA)
    assert refresh_tokens.find(digest(refresh_of(tokens))) is not None
    clock.now += timedelta(days=31).total_seconds()
    assert refresh_tokens.find(digest(refresh_of(tokens))) is None


def test_a_record_whose_session_already_ended_is_still_stored_with_an_expiry() -> None:
    clock = Clock()
    moment = lambda: datetime.fromtimestamp(clock.now, UTC)  # noqa: E731 — the test's clock
    store = InMemoryKeyValue(now=moment)
    refresh_tokens = KeyValueRefreshTokens(store, now=moment)
    ended = moment() - timedelta(minutes=1)
    refresh_tokens.save(
        RefreshRecord(
            digest="d-1",
            session="s-1",
            subject=ANA.subject,
            authenticated_at=ended,
            issued_at=ended,
            expires_at=ended,
            session_ends=ended,
        )
    )
    clock.now += 2
    assert refresh_tokens.find("d-1") is None


def test_signing_out_everywhere_ends_every_session_and_a_new_sign_in_works() -> None:
    clock = Clock()
    sessions = issuer(clock)
    before = sessions.issue(ANA)
    clock.now += 1.7  # a fraction into a second, as a real clock is
    sessions.revoke_subject(ANA.subject)
    with pytest.raises(exceptions.Unauthenticated, match="session revoked"):
        JwtProvider.for_token_issuer(sessions).authenticate(bearer(before))
    with pytest.raises(exceptions.Unauthenticated, match="session revoked"):
        sessions.refresh(refresh_of(before))
    again = sessions.issue(ANA)  # the same second: a password changed, then a new sign-in
    assert JwtProvider.for_token_issuer(sessions).authenticate(bearer(again)) is not None


def test_a_token_of_an_identity_provider_signed_out_everywhere_is_refused_by_the_second() -> (
    None
):
    clock = Clock()
    revocations = InMemoryRevocations(now=lambda: datetime.fromtimestamp(clock.now, UTC))
    clock.now += 0.6
    revocations.revoke_subject(ANA.subject, until=datetime.fromtimestamp(clock.now + 60, UTC))
    same_second = datetime.fromtimestamp(int(clock.now), UTC)
    second_before = datetime.fromtimestamp(int(clock.now) - 1, UTC)
    assert revocations.state(ANA.subject).revocation_reason(same_second) is None
    assert revocations.state(ANA.subject).revocation_reason(second_before) == "signed out"


def test_a_session_ends_idle_or_at_its_session_ttl() -> None:
    clock = Clock()
    sessions = issuer(clock, idle_ttl=timedelta(hours=1), session_ttl=timedelta(hours=3))
    tokens = sessions.issue(ANA)
    clock.now += 3601
    with pytest.raises(exceptions.Unauthenticated, match="session expired"):
        sessions.refresh(refresh_of(tokens))
    current = sessions.issue(ANA)
    for _ in range(5):
        clock.now += 3000
        try:
            current = sessions.refresh(refresh_of(current))
        except exceptions.Unauthenticated as ended:
            assert ended.reason in (
                "session expired",
                "unknown refresh token",
            )  # stored until its end
            break
    else:
        raise AssertionError("a session outlived session_ttl")


def test_the_sessions_a_person_is_signed_in_on() -> None:
    sessions = issuer()
    one, two = sessions.issue(ANA), sessions.issue(ANA)
    sessions.refresh(refresh_of(one))
    assert sorted(one.session for one in sessions.sessions_of(ANA.subject)) == sorted(
        [one.session, two.session]
    )


def test_other_services_verify_with_the_published_keys() -> None:
    keys = SigningKeys.private({"2026-09": PrivateKey.generate("ES256")}, "ES256")
    sessions = TokenIssuer("https://example.com", audience="portal", keys=keys)
    tokens = sessions.issue(ANA)
    published = PublicKeys(sessions.jwks()["keys"])
    elsewhere = JwtProvider(
        TrustedIssuer(
            "https://example.com",
            audience="portal",
            keys=published,
            mapping=TokenIssuer.mapping,
        )
    )
    identity = elsewhere.authenticate(bearer(tokens))
    assert identity is not None and identity.subject == "user:ana"
    with pytest.raises(exceptions.ProgrammingError, match="no JWKS"):
        issuer().jwks()


def test_embedded_permissions_are_refused_once_they_changed() -> None:
    revocations = InMemoryRevocations()
    sessions = TokenIssuer(
        "https://example.com",
        audience="portal",
        keys=SigningKeys.hmac({"k": SECRET}),
        revocations=revocations,
        embed_permissions=True,
    )
    tokens = sessions.issue(ANA.model_copy(update={"permissions": frozenset({"dues.pay"})}))
    identity = JwtProvider.for_token_issuer(sessions).authenticate(bearer(tokens))
    assert identity is not None and identity.permissions == {"dues.pay"}
    revocations.bump_permissions(ANA.subject)
    with pytest.raises(exceptions.Unauthenticated, match="permissions changed"):
        JwtProvider.for_token_issuer(sessions).authenticate(bearer(tokens))


class TestInMemoryRefreshTokens(RefreshTokensContract):
    def make_store(self) -> RefreshTokens:
        return InMemoryRefreshTokens()


class TestKeyValueRefreshTokens(RefreshTokensContract):
    def make_store(self) -> RefreshTokens:
        return KeyValueRefreshTokens(InMemoryKeyValue())


class TestRefreshTokensOnRedis(RefreshTokensContract):
    def make_store(self) -> RefreshTokens:
        return KeyValueRefreshTokens(RedisKeyValue(fakeredis.FakeRedis()))


class Granted:
    """A resolver whose grants a test changes — the project's role table."""

    def __init__(self, permissions: set[str]) -> None:
        self.permissions = permissions

    def resolve(self, identity: Identity) -> Identity:
        return identity.model_copy(
            update={"permissions": identity.permissions | frozenset(self.permissions)}
        )


def test_a_refreshed_token_carries_its_roles_and_resolves_its_permissions_anew() -> None:
    clock = Clock()
    granted = Granted({"dues.pay"})
    sessions = issuer(clock, embed_permissions=True, resolvers=[granted])
    tokens = sessions.issue(ANA)
    first = JwtProvider.for_token_issuer(sessions).authenticate(bearer(tokens))
    assert first is not None
    assert (first.roles, first.permissions) == ({"member"}, {"dues.pay"})
    granted.permissions = set()
    assert sessions.revocations is not None
    sessions.revocations.bump_permissions(ANA.subject)  # what GrantAdministration does
    with pytest.raises(exceptions.Unauthenticated, match="permissions changed"):
        JwtProvider.for_token_issuer(sessions).authenticate(bearer(tokens))
    refreshed = JwtProvider.for_token_issuer(sessions).authenticate(
        bearer(sessions.refresh(refresh_of(tokens)))
    )
    assert refreshed is not None
    assert (refreshed.roles, refreshed.permissions) == ({"member"}, frozenset())


def test_embedded_permissions_are_refused_once_its_tenants_or_every_tenants_change() -> None:
    sessions = issuer(Clock(), embed_permissions=True, resolvers=[Granted({"dues.pay"})])
    assert sessions.revocations is not None
    for scope in ("tenant:acme", "tenant:*"):  # a tenant role changed; a shared one
        tokens = sessions.issue(ANA)
        assert JwtProvider.for_token_issuer(sessions).authenticate(bearer(tokens)) is not None
        sessions.revocations.bump_permissions(scope)
        with pytest.raises(exceptions.Unauthenticated, match="permissions changed"):
            JwtProvider.for_token_issuer(sessions).authenticate(bearer(tokens))
    other = sessions.issue(ANA.model_copy(update={"tenant": "other"}))
    sessions.revocations.bump_permissions("tenant:acme")
    assert (
        JwtProvider.for_token_issuer(sessions).authenticate(bearer(other)) is not None
    )  # not its tenant


def test_embedding_permissions_with_refresh_tokens_needs_resolvers() -> None:
    with pytest.raises(exceptions.ProgrammingError, match="needs resolvers="):
        issuer(embed_permissions=True)


def test_a_role_given_in_the_store_holds_and_taken_away_is_gone_from_the_session() -> None:
    catalog = GrantCatalog([Role("dues.approver", "Approver", grants={"dues.approve"})])
    grants = Grants(catalog, store=InMemoryKeyValue())
    with security.as_system("the treasurer approves dues"):
        grants.assign(ANA.subject, "dues.approver", tenant="acme")
    sessions = issuer(resolvers=[grants])
    provider = JwtProvider.for_token_issuer(sessions)  # resolves as the issuer does
    tokens = sessions.issue(ANA)
    held = provider.authenticate(bearer(tokens))
    assert held is not None and held.roles == {"member", "dues.approver"}
    with security.as_system("the treasurer left"):
        grants.unassign(ANA.subject, "dues.approver", tenant="acme")
    for token in (tokens, sessions.refresh(refresh_of(tokens))):
        identity = provider.authenticate(bearer(token))
        assert identity is not None
        assert (identity.roles, identity.permissions) == ({"member"}, frozenset())


def test_a_session_signed_out_of_is_off_the_list() -> None:
    sessions = issuer()
    left, current = sessions.issue(ANA), sessions.issue(ANA)
    sessions.revoke(left.access_token.get_secret_value())
    assert [one.session for one in sessions.sessions_of(ANA.subject)] == [current.session]
    sessions.revoke_subject(ANA.subject)
    assert sessions.sessions_of(ANA.subject) == []


def test_the_index_of_sessions_lists_only_the_live_ones_and_ends_with_the_last() -> None:
    clock = Clock()
    moment = lambda: datetime.fromtimestamp(clock.now, UTC)  # noqa: E731 — the test's clock
    store = InMemoryKeyValue(now=moment)
    refresh_tokens = KeyValueRefreshTokens(store, now=moment)
    sessions = issuer(clock, refresh_tokens=refresh_tokens)
    sessions.issue(ANA)
    clock.now += timedelta(days=31).total_seconds()
    later = sessions.issue(ANA)
    sessions.refresh(refresh_of(later))
    index = store.get(refresh_tokens._index_key(ANA.subject))
    assert index is not None and list(json.loads(index)) == [later.session]
    clock.now += timedelta(days=31).total_seconds()
    assert store.get(refresh_tokens._index_key(ANA.subject)) is None


class FailingWrites(InMemoryKeyValue):
    """A store that stops answering writes while `down`."""

    down = False

    def set(self, key: str, value: bytes, ttl: timedelta | None = None) -> None:
        if self.down:
            raise StoreUnavailable("down")
        super().set(key, value, ttl)


def test_a_store_failing_in_a_refresh_leaves_the_token_to_retry() -> None:
    clock = Clock()
    store = FailingWrites()
    sessions = issuer(clock, refresh_tokens=KeyValueRefreshTokens(store))
    spent = refresh_of(sessions.issue(ANA))
    store.down = True
    with pytest.raises(StoreUnavailable):
        sessions.refresh(spent)
    store.down = False
    clock.now += 60
    assert sessions.refresh(spent).refresh_token is not None


def test_a_logout_holds_on_a_bounded_context_with_a_store_of_its_own() -> None:
    sessions = TokenIssuer(
        "https://example.com",
        audience="portal",
        keys=SigningKeys.hmac({"2026-09": SECRET}),
        refresh_tokens=KeyValueRefreshTokens(),
        revocations=KeyValueRevocations(),
    )
    members = BoundedContext("members-own-store", log_after_execution=False)
    members.store_context_in(KeyValueContexts(InMemoryKeyValue()))
    access = AccessControl(providers=[JwtProvider.for_token_issuer(sessions)])

    class CommandSignOut(DataTransferObject):
        token: str

    @members.feature(CommandSignOut)
    class SignOut(Feature):
        def execute(self, dto: CommandSignOut) -> None:
            sessions.revoke(dto.token)

    access.on(members)
    tokens = sessions.issue(ANA)
    members(CommandSignOut(token=tokens.access_token.get_secret_value()))
    with pytest.raises(exceptions.Unauthenticated, match="session revoked"):
        with security.authenticated_as(members, bearer(tokens)):
            pass


def test_replicas_of_a_bounded_context_share_its_sessions_through_its_own_store() -> None:
    shared = InMemoryKeyValue()  # the Redis only the bounded context was given

    class CommandSignIn(DataTransferObject):
        subject: str

    class CommandRenew(DataTransferObject):
        refresh_token: str

    class Renewed(DataTransferObject):
        refresh_token: str

    def replica(name: str) -> BoundedContext:
        sessions = TokenIssuer(
            "https://example.com",
            audience="portal",
            keys=SigningKeys.hmac({"2026-09": SECRET}),
            refresh_tokens=KeyValueRefreshTokens(),
            revocations=KeyValueRevocations(),
        )
        members = BoundedContext(name, log_after_execution=False)
        members.store_context_in(KeyValueContexts(shared))

        @members.feature(CommandSignIn)
        class SignIn(Feature):
            def execute(self, dto: CommandSignIn) -> Renewed:
                return Renewed(refresh_token=refresh_of(sessions.issue(ANA)))

        @members.feature(CommandRenew)
        class Renew(Feature):
            def execute(self, dto: CommandRenew) -> Renewed:
                return Renewed(refresh_token=refresh_of(sessions.refresh(dto.refresh_token)))

        return members

    first, second = replica("members-replica-a"), replica("members-replica-b")
    signed_in = first(CommandSignIn(subject=ANA.subject), Renewed)
    assert KeyValueRefreshTokens(shared).find(digest(signed_in.refresh_token)) is not None
    assert second(CommandRenew(refresh_token=signed_in.refresh_token), Renewed).refresh_token
