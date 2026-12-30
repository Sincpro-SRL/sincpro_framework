"""What a session leaves in the store: the same however many times it was refreshed and by however
many clients, and a token used long ago still recognized."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.plugins.auth import Identity
from sincpro_framework.plugins.auth.accounts import RefreshRecord, RefreshTokens, WhenReused
from sincpro_framework.plugins.auth.accounts.adapters.database_refresh_tokens import (
    DatabaseRefreshTokens,
)
from sincpro_framework.plugins.auth.accounts.adapters.refresh_tokens import (
    InMemoryRefreshTokens,
    KeyValueRefreshTokens,
)
from sincpro_framework.plugins.auth.common.domain import exceptions
from sincpro_framework.plugins.auth.common.infrastructure.digests import digest
from tests.plugins.auth import test_database_stores
from tests.plugins.auth.test_token_issuer import ANA, Clock, issuer, refresh_of

MINUTES = 60.0


def _in_memory(clock: Clock) -> tuple[RefreshTokens, Callable[[], int]]:
    """Refresh tokens on a key-value store, and how many keys it holds now."""
    written: set[str] = set()

    class Recorded(InMemoryKeyValue):
        def set(self, key: str, *rest, **options) -> None:
            written.add(key)
            super().set(key, *rest, **options)

    moment = lambda: datetime.fromtimestamp(clock.now, UTC)  # noqa: E731 — the test's clock
    store = Recorded(now=moment)
    tokens = KeyValueRefreshTokens(store, now=moment)
    return tokens, lambda: sum(store.get(one) is not None for one in written)


def _on_a_database(clock: Clock) -> tuple[RefreshTokens, Callable[[], int]]:
    """Refresh tokens in a table, and how many rows it has now."""
    shared = test_database_stores.database()
    table = test_database_stores.refresh_tokens
    tokens = DatabaseRefreshTokens(
        shared, table, now=lambda: datetime.fromtimestamp(clock.now, UTC)
    )

    def rows() -> int:
        with shared.session() as session:
            return session.execute(select(func.count()).select_from(table)).scalar_one()

    return tokens, rows


@pytest.fixture(params=[_in_memory, _on_a_database], ids=["key_value", "database"])
def stored(request) -> tuple[Clock, RefreshTokens, Callable[[], int]]:
    clock = Clock()
    return clock, *request.param(clock)


def test_a_session_refreshed_for_a_month_leaves_what_its_first_days_did(stored) -> None:
    clock, refresh_tokens, count = stored
    sessions = issuer(clock, refresh_tokens=refresh_tokens)
    tokens = sessions.issue(ANA)
    for _ in range(10):
        clock.now += 15 * MINUTES
        tokens = sessions.refresh(refresh_of(tokens))
    after_ten = count()
    for _ in range(60):
        clock.now += 15 * MINUTES
        tokens = sessions.refresh(refresh_of(tokens))
    assert count() <= after_ten
    assert [one.session for one in sessions.sessions_of(ANA.subject)] == [tokens.session]


def test_many_clients_of_one_session_leave_what_one_client_does(stored) -> None:
    """One stores each new token, one goes on with the first it was given, and two tabs refresh at
    once: the session stays one record."""
    clock, refresh_tokens, count = stored
    sessions = issuer(clock, refresh_tokens=refresh_tokens)
    signed_in = sessions.issue(ANA)
    first, stores_it = refresh_of(signed_in), refresh_of(signed_in)
    for _ in range(3):
        clock.now += 15 * MINUTES
        stores_it = refresh_of(sessions.refresh(stores_it))
        sessions.refresh(first)
        sessions.refresh(first)
    after_three = count()
    for _ in range(20):
        clock.now += 15 * MINUTES
        stores_it = refresh_of(sessions.refresh(stores_it))
        sessions.refresh(first)
        sessions.refresh(first)
    assert count() <= after_three
    assert [one.session for one in sessions.sessions_of(ANA.subject)] == [signed_in.session]


def test_a_token_used_long_ago_and_again_is_recognized(stored) -> None:
    clock, refresh_tokens, _ = stored
    sessions = issuer(
        clock, refresh_tokens=refresh_tokens, when_reused=WhenReused.REVOKE_SESSION
    )
    stolen = sessions.issue(ANA)
    live = stolen
    for _ in range(5):
        clock.now += 60 * MINUTES
        live = sessions.refresh(refresh_of(live))
    assert refresh_tokens.find(digest(refresh_of(stolen))) is None  # forgotten by the store
    with pytest.raises(exceptions.Unauthenticated, match="reused: the session was revoked"):
        sessions.refresh(refresh_of(stolen))
    with pytest.raises(exceptions.Unauthenticated, match="session revoked"):
        sessions.refresh(refresh_of(live))


def test_who_knows_only_the_session_cannot_end_it(stored) -> None:
    """The session is in every access token: a refresh token written with it, of no family of
    the session's, is unknown — and nobody is signed out."""
    clock, refresh_tokens, _ = stored
    sessions = issuer(clock, refresh_tokens=refresh_tokens)
    tokens = sessions.issue(ANA)
    for forged in (
        f"rt_{tokens.session}~guess~guess",
        f"rt_{tokens.session}~~",
        f"rt_{tokens.session}",
    ):
        with pytest.raises(exceptions.Unauthenticated, match="unknown refresh token"):
            sessions.refresh(forged)
        sessions.revoke(forged)
    assert sessions.refresh(refresh_of(tokens)).session == tokens.session


def test_a_token_of_another_client_is_refused_and_ends_nothing(stored) -> None:
    clock, refresh_tokens, _ = stored
    sessions = issuer(
        clock, refresh_tokens=refresh_tokens, when_reused=WhenReused.REVOKE_SESSION
    )
    first = sessions.issue(ANA, client="app")
    live = first
    for _ in range(2):
        clock.now += 60 * MINUTES
        live = sessions.refresh(refresh_of(live), client="app")
    with pytest.raises(exceptions.Unauthenticated, match="another client"):
        sessions.refresh(refresh_of(first), client="other")
    assert sessions.refresh(refresh_of(live), client="app").session == live.session


def _issued_before_families(refresh_tokens: RefreshTokens, clock: Clock) -> str:
    """A session whose token carries neither session nor family — saved as one always was."""
    now = datetime.fromtimestamp(clock.now, UTC)
    refresh_tokens.save(
        RefreshRecord(
            digest=digest("rt_opaque"),
            session="sid_old",
            subject=ANA.subject,
            authenticated_at=now,
            issued_at=now,
            expires_at=now + timedelta(days=14),
            session_ends=now + timedelta(days=30),
        )
    )
    return "rt_opaque"


def test_a_token_without_a_family_works_and_is_recognized_until_the_end(stored) -> None:
    clock, refresh_tokens, _ = stored
    sessions = issuer(
        clock, refresh_tokens=refresh_tokens, when_reused=WhenReused.REVOKE_SESSION
    )
    old = _issued_before_families(refresh_tokens, clock)
    live = sessions.refresh(old)
    assert live.session == "sid_old"
    for _ in range(3):
        clock.now += 60 * MINUTES
        live = sessions.refresh(refresh_of(live))
    with pytest.raises(exceptions.Unauthenticated, match="reused"):
        sessions.refresh(old)


def test_the_sessions_that_ended_are_deleted_from_the_table_at_the_next_sign_in() -> None:
    clock = Clock()
    refresh_tokens, rows = _on_a_database(clock)
    sessions = issuer(clock, refresh_tokens=refresh_tokens)
    for _ in range(3):
        sessions.issue(ANA)
    sessions.issue(Identity.user("user:eve"))
    clock.now += timedelta(days=31).total_seconds()
    sessions.issue(ANA)
    assert rows() == 2  # ana's new one, and eve's, deleted when eve signs in again


def test_a_store_that_forgets_nothing_needs_no_find_session() -> None:
    """The port's default: a project's own store recognizes a token by the record it has."""

    class Own(InMemoryRefreshTokens):
        def find_session(self, session: str) -> RefreshRecord | None:
            return RefreshTokens.find_session(self, session)

    clock = Clock()
    moment = lambda: datetime.fromtimestamp(clock.now, UTC)  # noqa: E731 — the test's clock
    refused = issuer(
        clock,
        refresh_tokens=Own(now=moment),
        when_reused=WhenReused.REFUSE,
        reuse_grace=timedelta(seconds=1),
    )
    accepted = issuer(clock, refresh_tokens=Own(now=moment))
    for sessions in (refused, accepted):
        first = sessions.issue(ANA)
        sessions.refresh(refresh_of(first))
        clock.now += 5
        if sessions is accepted:
            assert sessions.refresh(refresh_of(first)).session == first.session
            continue
        with pytest.raises(exceptions.Unauthenticated, match="already used"):
            sessions.refresh(refresh_of(first))
