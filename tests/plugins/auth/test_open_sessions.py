"""No session ends another, and no client of a session ends it for the others, unless the project
says so (#525): what a refresh token used again gets is `when_reused`, per issuer, per client or
per tenant — accepted by default, refused, or the session ended."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest

from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.plugins.auth import Assurance, Identity, Unauthenticated
from sincpro_framework.plugins.auth.accounts import (
    IssuedTokens,
    RefreshRecord,
    RefreshTokenReused,
    RefreshTokens,
    SessionLifetime,
    SignedOut,
    TokenIssuer,
    WhenReused,
)
from sincpro_framework.plugins.auth.accounts.adapters.database_refresh_tokens import (
    DatabaseRefreshTokens,
)
from sincpro_framework.plugins.auth.accounts.adapters.refresh_tokens import (
    InMemoryRefreshTokens,
    KeyValueRefreshTokens,
)
from sincpro_framework.plugins.auth.accounts.adapters.session_attributes import (
    InMemorySessionAttributes,
    KeyValueSessionAttributes,
)
from sincpro_framework.plugins.auth.common.domain import exceptions
from sincpro_framework.plugins.auth.server.adapters.jwt_provider import JwtProvider
from tests.plugins.auth import test_database_stores
from tests.plugins.auth.test_session_tenants_and_logout import Members, Recorder
from tests.plugins.auth.test_token_issuer import Clock, bearer, issuer, refresh_of

ANA = Identity.user("user:ana", tenant="acme")
EVERY_ANSWER = pytest.mark.parametrize("answer", list(WhenReused))


def is_let_in(sessions: TokenIssuer, tokens: IssuedTokens) -> bool:
    """Whether a call with the access token of `tokens` runs."""
    try:
        found = JwtProvider.for_token_issuer(sessions).authenticate(bearer(tokens))
    except Unauthenticated:
        return False
    return found is not None


# --- open by default ------------------------------------------------------------------------


@EVERY_ANSWER
def test_a_person_signed_in_twice_works_on_both_whatever_happens_to_one(answer):
    clock = Clock()
    sessions = issuer(clock, when_reused=answer)
    phone, laptop = sessions.issue(ANA), sessions.issue(ANA)
    spent = refresh_of(phone)
    sessions.refresh(spent)
    clock.advance(timedelta(hours=1))
    try:
        sessions.refresh(spent)
    except Unauthenticated:
        assert answer is not WhenReused.ACCEPT

    laptop = sessions.refresh(refresh_of(laptop))

    assert is_let_in(sessions, laptop)
    assert laptop.session in [one.session for one in sessions.sessions_of("user:ana")]


def test_two_clients_that_share_a_credential_both_go_on_for_as_long_as_the_session():
    """Two connectors configured with one refresh token, each storing the new one it gets."""
    clock = Clock()
    sessions = issuer(clock)
    shared = sessions.issue(ANA)
    one = other = refresh_of(shared)
    for _ in range(100):
        clock.advance(timedelta(hours=6))
        renewed, renewed_too = sessions.refresh(one), sessions.refresh(other)
        assert is_let_in(sessions, renewed) and is_let_in(sessions, renewed_too)
        assert renewed.session == renewed_too.session == shared.session
        one, other = refresh_of(renewed), refresh_of(renewed_too)


def test_a_client_that_never_stores_the_new_token_goes_on_with_the_one_it_has():
    clock = Clock()
    sessions = issuer(clock)
    signed_in = sessions.issue(ANA)
    for _ in range(100):
        clock.advance(timedelta(hours=6))
        assert is_let_in(sessions, sessions.refresh(refresh_of(signed_in)))


def test_accepting_a_token_again_tells_nobody():
    clock, told = Clock(), Recorder()
    sessions = issuer(clock, publisher=told)
    spent = refresh_of(sessions.issue(ANA))
    sessions.refresh(spent)
    clock.advance(timedelta(hours=1))
    sessions.refresh(spent)
    assert told.of(RefreshTokenReused) == []


@EVERY_ANSWER
def test_a_session_ends_when_it_should_whatever_a_token_used_again_gets(answer):
    clock = Clock()
    sessions = issuer(clock, when_reused=answer, session_ttl=timedelta(days=30))
    spent = refresh_of(sessions.issue(ANA))
    clock.advance(timedelta(days=31))
    with pytest.raises(Unauthenticated):
        sessions.refresh(spent)


class CountedReads(InMemoryKeyValue):
    """A store every replica shares, counting the reads asked of it: each one crosses the
    network."""

    reads = 0

    def get_many(self, keys: list[str]) -> list[bytes | None]:
        self.reads += 1
        return super().get_many(keys)


def test_what_is_done_to_one_session_costs_the_same_with_forty_open_as_with_one():
    asked: list[list[int]] = []
    for others in (0, 39):
        store = CountedReads()
        sessions = issuer(
            refresh_tokens=KeyValueRefreshTokens(store),
            session_attributes=KeyValueSessionAttributes(store),
            memberships=Members({"user:ana": ["acme", "globex"]}),
        )
        mine = sessions.issue(ANA).session
        for _ in range(others):
            sessions.issue(ANA)
        cost: list[int] = []
        for done in (
            lambda: sessions.update_session(mine, "user:ana", {"plan": "pro"}),
            lambda: sessions.switch_tenant(mine, "user:ana", "globex"),
            lambda: sessions.revoke_session(mine, "user:ana"),
        ):
            store.reads = 0
            done()
            cost.append(store.reads)
        asked.append(cost)

    assert asked[0] == asked[1]


class ForgetsNoToken(InMemoryRefreshTokens):
    """A project's own store, which finds a session only among its subject's."""

    def find_session(self, session: str) -> RefreshRecord | None:
        return RefreshTokens.find_session(self, session)


def in_a_table(now: Callable[[], datetime]) -> RefreshTokens:
    return DatabaseRefreshTokens(
        test_database_stores.database(), test_database_stores.refresh_tokens, now=now
    )


@pytest.mark.parametrize(
    "refresh_tokens",
    [InMemoryRefreshTokens, in_a_table, ForgetsNoToken],
    ids=["key value", "table", "forgets no token"],
)
def test_only_the_session_named_is_changed_and_only_by_whose_it_is(refresh_tokens):
    clock, told = Clock(), Recorder()
    now = lambda: datetime.fromtimestamp(clock.now, UTC)  # noqa: E731 — the test's clock
    sessions = issuer(
        clock,
        publisher=told,
        refresh_tokens=refresh_tokens(now=now),
        session_attributes=InMemorySessionAttributes(now=now),
        memberships=Members({"user:ana": ["acme", "globex"]}),
    )
    phone, laptop = sessions.issue(ANA), sessions.issue(ANA)
    of_eve = sessions.issue(Identity.user("user:eve", tenant="acme"))

    sessions.switch_tenant(phone.session, "user:ana", "globex")
    with pytest.raises(Unauthenticated, match="the session ended"):
        sessions.switch_tenant(of_eve.session, "user:ana", "globex")
    where = {one.session: one.tenant for one in sessions.sessions_of("user:ana")}
    assert where == {phone.session: "globex", laptop.session: "acme"}

    sessions.revoke_session(phone.session, "user:ana")
    assert [(one.session, one.tenant) for one in told.of(SignedOut)] == [
        (phone.session, "globex")
    ]
    with pytest.raises(Unauthenticated, match="the session ended"):
        sessions.update_session(phone.session, "user:ana", {"plan": "pro"})
    assert is_let_in(sessions, laptop) and is_let_in(sessions, of_eve)

    clock.advance(sessions.idle_ttl)
    with pytest.raises(Unauthenticated, match="the session ended"):
        sessions.update_session(laptop.session, "user:ana", {"plan": "pro"})


def test_refresh_tokens_need_no_revocations():
    clock = Clock()
    sessions = issuer(clock, revocations=None)
    signed_in = sessions.issue(ANA)
    clock.advance(timedelta(hours=1))
    renewed = sessions.refresh(refresh_of(signed_in))
    assert is_let_in(sessions, renewed)
    assert [one.session for one in sessions.sessions_of("user:ana")] == [signed_in.session]
    with pytest.raises(exceptions.ProgrammingError, match="needs revocations="):
        sessions.revoke_session(signed_in.session)


# --- what a project may choose instead ------------------------------------------------------


def test_refusing_refuses_that_call_and_the_session_goes_on():
    clock, told = Clock(), Recorder()
    sessions = issuer(clock, publisher=told, when_reused=WhenReused.REFUSE)
    first = sessions.issue(ANA)
    second = sessions.refresh(refresh_of(first))
    clock.advance(timedelta(minutes=1))

    with pytest.raises(Unauthenticated, match="already used"):
        sessions.refresh(refresh_of(first))

    assert is_let_in(sessions, sessions.refresh(refresh_of(second)))
    [reused] = told.of(RefreshTokenReused)
    assert (reused.entity_id, reused.session, reused.tenant, reused.session_revoked) == (
        "user:ana",
        first.session,
        "acme",
        False,
    )


def test_revoking_the_session_ends_it_for_everybody_who_holds_a_token_of_it():
    clock, told = Clock(), Recorder()
    sessions = issuer(clock, publisher=told, when_reused=WhenReused.REVOKE_SESSION)
    first = sessions.issue(ANA)
    second = sessions.refresh(refresh_of(first))
    clock.advance(timedelta(minutes=1))

    with pytest.raises(Unauthenticated, match="the session was revoked"):
        sessions.refresh(refresh_of(first))

    assert not is_let_in(sessions, second)
    with pytest.raises(Unauthenticated, match="session revoked"):
        sessions.refresh(refresh_of(second))
    with pytest.raises(Unauthenticated, match="session revoked"):
        sessions.refresh(refresh_of(first))
    [reused] = told.of(RefreshTokenReused)
    assert reused.session_revoked


@pytest.mark.parametrize("answer", [WhenReused.REFUSE, WhenReused.REVOKE_SESSION])
def test_two_tabs_refreshing_at_once_are_one_use(answer):
    clock = Clock()
    sessions = issuer(clock, when_reused=answer)
    shared = refresh_of(sessions.issue(ANA))
    one_tab = sessions.refresh(shared)
    clock.advance(timedelta(seconds=5))
    other_tab = sessions.refresh(shared)
    clock.advance(timedelta(hours=1))
    assert sessions.refresh(refresh_of(one_tab)) and sessions.refresh(refresh_of(other_tab))


def test_a_session_ended_stays_ended_for_as_long_as_its_newest_token_would_have_worked():
    """The token used again was issued long before the newest: the revocation outlives the one
    that would still work."""
    clock = Clock()
    sessions = issuer(clock, when_reused=WhenReused.REVOKE_SESSION)
    first = sessions.issue(ANA)
    clock.advance(timedelta(days=13))
    second = sessions.refresh(refresh_of(first))
    clock.advance(timedelta(minutes=1))
    with pytest.raises(Unauthenticated, match="the session was revoked"):
        sessions.refresh(refresh_of(first))
    clock.advance(timedelta(days=5))
    with pytest.raises(Unauthenticated, match="session revoked"):
        sessions.refresh(refresh_of(second))


def test_ending_a_session_needs_somewhere_to_write_it():
    with pytest.raises(exceptions.ProgrammingError, match="needs revocations="):
        issuer(Clock(), revocations=None, when_reused=WhenReused.REVOKE_SESSION)


class DecidedPerSession(TokenIssuer):
    """Who signs in from the public web is protected; so is a tenant that asks for it; a session
    opened with a security key lives longer."""

    def when_reused_for(self, identity: Identity, client: str | None) -> WhenReused:
        if client == "public-web" or identity.tenant == "bank":
            return WhenReused.REFUSE
        return super().when_reused_for(identity, client)

    def lifetime_for(self, identity: Identity, client: str | None) -> SessionLifetime:
        if "hwk" in identity.assurance.methods:
            return SessionLifetime(idle=timedelta(days=90), at_most=None)
        return super().lifetime_for(identity, client)


@pytest.mark.parametrize(
    ("identity", "client", "accepted"),
    [
        (ANA, "odoo-connector", True),
        (ANA, "public-web", False),
        (Identity.user("user:eve", tenant="bank"), "odoo-connector", False),
    ],
)
def test_what_a_token_used_again_gets_is_decided_per_client_and_per_tenant(
    identity, client, accepted
):
    clock = Clock()
    sessions = issuer(clock, DecidedPerSession)
    spent = refresh_of(sessions.issue(identity, client=client))
    sessions.refresh(spent)
    clock.advance(timedelta(hours=1))
    if accepted:
        assert is_let_in(sessions, sessions.refresh(spent))
        return
    with pytest.raises(Unauthenticated, match="already used"):
        sessions.refresh(spent)


def test_a_decision_per_session_sees_how_the_person_authenticated():
    clock = Clock()
    sessions = issuer(clock, DecidedPerSession)
    strong = sessions.issue(ANA, assurance=Assurance(methods=frozenset({"hwk"})))
    usual = sessions.issue(ANA, assurance=Assurance(methods=frozenset({"pwd"})))
    clock.advance(timedelta(days=60))
    assert is_let_in(sessions, sessions.refresh(refresh_of(strong)))
    with pytest.raises(Unauthenticated):
        sessions.refresh(refresh_of(usual))
