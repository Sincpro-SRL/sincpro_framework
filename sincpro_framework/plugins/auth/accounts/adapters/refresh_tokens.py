"""Where the refresh tokens a `TokenIssuer` issued live — on a `KeyValueStore` every replica
shares (`KeyValueRefreshTokens`), or in this process (`InMemoryRefreshTokens`, the same over an
`InMemoryKeyValue`). A table of the project's is `DatabaseRefreshTokens`, in `data_layer.orm`.

    KeyValueRefreshTokens()                         the running context's store
    KeyValueRefreshTokens(RedisKeyValue(...))       one given
    InMemoryRefreshTokens()                         a test, a CLI, one replica

Context: stored by digest, the live record of a session lives until the session ends — at least a
second, never without an expiry — so the store sweeps what ended; a rotated one, `rotated_ttl`
more, so a session takes the same room whether it was refreshed once or ten thousand times. Rotating is a compare-and-set on the record,
so of two refreshes racing with one token exactly one wins — the other finds the token
used. The live token of each session is indexed per subject for a "signed in on" screen:
the index drops the sessions that ended and lives as long as its last one, so it never grows with
every session a person ever opened.
"""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial

from sincpro_framework.data_layer.store import KeyValueStore
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.exceptions import ServiceUnavailableError
from sincpro_framework.plugins.auth.accounts.domain.refresh_tokens import (
    RefreshRecord,
    RefreshTokens,
)
from sincpro_framework.plugins.auth.common.adapters.key_value import KeyValueStoreMixin
from sincpro_framework.plugins.auth.common.infrastructure.digests import digest
from sincpro_framework.sincpro_logger import logger

MIN_TTL = timedelta(seconds=1)
"""The shortest a record is stored — one whose session already ended still expires."""


ROTATED_TTL = timedelta(minutes=10)
"""How long a rotated token is remembered — past it, its family recognizes it."""


class KeyValueRefreshTokens(KeyValueStoreMixin, RefreshTokens):
    """Refresh tokens on a `KeyValueStore`, the live one of a session until the session ends."""

    warn_when_unshared = True

    def __init__(
        self,
        store: KeyValueStore | None = None,
        prefix: str = "sincpro:auth:refresh",
        now: Callable[[], datetime] = partial(datetime.now, UTC),
        rotated_ttl: timedelta = ROTATED_TTL,
    ) -> None:
        """`store` pins one instead of the running context's; `rotated_ttl` how long a rotated
        token is remembered — longer than the issuer's `reuse_grace`."""
        self._init_key_value_store(store, prefix)
        self.now = now
        self.rotated_ttl = rotated_ttl

    def _key(self, digest: str) -> str:
        return f"{self.prefix}:token:{digest}"

    def _session_key(self, session: str) -> str:
        return f"{self.prefix}:session:{session}"

    def _index_key(self, subject: str) -> str:
        return f"{self.prefix}:sessions:{digest(subject)}"

    def _ttl(self, record: RefreshRecord) -> timedelta:
        """How long `record` is stored: until its session ends — or, a session with no absolute
        end, until it stops working (`expires_at`) — `MIN_TTL` at least. A rotated one of a
        known family, `rotated_ttl` at most."""
        lives = (record.session_ends or record.expires_at) - self.now()
        if record.rotated_at is not None and record.family is not None:
            lives = min(lives, self.rotated_ttl)
        return max(lives, MIN_TTL)

    def _point_session(self, record: RefreshRecord) -> None:
        """The session of `record` pointed at it, its newest token."""
        self.store().set(
            self._session_key(record.session), record.digest.encode(), self._ttl(record)
        )

    def _index_session(self, record: RefreshRecord) -> None:
        """The subject's index maps each live session to its token and its end — the record's
        session written in, the ended ones dropped, the index living until its last session
        ends — by compare-and-set."""

        def indexed(raw: bytes | None) -> tuple[bytes, timedelta]:
            now = self.now().timestamp()
            sessions = {
                session: entry
                for session, entry in ({} if raw is None else json.loads(raw)).items()
                if entry["ends"] > now
            }
            sessions[record.session] = {
                "token": record.digest,
                "ends": record.ends_at.timestamp(),
            }
            lives = timedelta(seconds=max(one["ends"] for one in sessions.values()) - now)
            return json.dumps(sessions, sort_keys=True).encode(), max(lives, MIN_TTL)

        self.read_modify_write(self._index_key(record.subject), indexed)

    def save(self, record: RefreshRecord) -> None:
        """Under its digest, living until its session ends, and indexed under its subject by
        compare-and-set."""
        self.store().set(
            self._key(record.digest), record.model_dump_json().encode(), self._ttl(record)
        )
        self._point_session(record)
        self._index_session(record)

    def find(self, digest: str) -> RefreshRecord | None:
        """The record of `digest` — `None` when unknown, forgotten or past its session."""
        raw = self.store().get(self._key(digest))
        return None if raw is None else RefreshRecord.model_validate_json(raw)

    def find_session(self, session: str) -> RefreshRecord | None:
        """The token `session` was last given — `None` when it ended."""
        newest = self.store().get(self._session_key(session))
        return None if newest is None else self.find(newest.decode())

    def rotate(self, digest: str, successor: RefreshRecord, at: datetime) -> bool:
        """The record marked rotated only if it still holds what was read — of racing rotations
        one wins — its successor stored before it.

        1. Unknown, or rotated already: `False`.
        2. The successor stored first: a store failing before the mark leaves the token unspent
           — the client retries with it — never a session whose live token was never stored.
        3. The mark, by compare-and-set; lost, the successor is deleted: `False`.
        Final: the session, then the subject's index, pointed at the successor — a store failing there leaves the
        session working, only missing from "signed in on" until its next refresh.
        """
        store = self.store()
        raw = store.get(self._key(digest))
        if raw is None:
            return False
        current = RefreshRecord.model_validate_json(raw)
        if current.rotated_at is not None:
            return False
        store.set(
            self._key(successor.digest),
            successor.model_dump_json().encode(),
            self._ttl(successor),
        )
        rotated = current.model_copy(update={"rotated_at": at})
        if not store.replace(
            self._key(digest), raw, rotated.model_dump_json().encode(), self._ttl(rotated)
        ):
            store.delete(self._key(successor.digest))
            return False
        self._point_session(successor)
        try:
            self._index_session(successor)
        except ServiceUnavailableError:
            logger.warning(
                "a refreshed session was not indexed: it works, missing from its subject's list",
                session=successor.session[:12],
            )
        return True

    def sessions_of(self, subject: str) -> list[RefreshRecord]:
        """The subject's index read, then its tokens together: the ones not rotated, nor past
        their expiry or their session's end — oldest first."""
        raw = self.store().get(self._index_key(subject))
        if raw is None:
            return []
        now = self.now()
        stored = self.store().get_many(
            [self._key(one["token"]) for one in json.loads(raw).values()]
        )
        found = [RefreshRecord.model_validate_json(one) for one in stored if one is not None]
        return sorted(
            (one for one in found if one.rotated_at is None and now < one.ends_at),
            key=lambda one: one.issued_at,
        )


class InMemoryRefreshTokens(KeyValueRefreshTokens):
    """Refresh tokens in this process — a test, a CLI, one replica; what ended is swept."""

    def __init__(self, now: Callable[[], datetime] = partial(datetime.now, UTC)) -> None:
        super().__init__(InMemoryKeyValue(now=now), now=now)
