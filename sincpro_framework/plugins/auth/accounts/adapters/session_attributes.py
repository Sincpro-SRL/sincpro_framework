"""Where what a session holds on the server is stored — on a `KeyValueStore` every replica shares
(`KeyValueSessionAttributes`), or in this process (`InMemorySessionAttributes`).

    KeyValueSessionAttributes()                       the running context's store
    KeyValueSessionAttributes(RedisKeyValue(...))     one given
    InMemorySessionAttributes()                       a test, a CLI, one replica

Context: keyed by the digest of the session id, never the id a token carries, as JSON — so a copy
of the store tells nobody which session holds what.
"""

import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

from sincpro_framework.data_layer.store import KeyValueStore
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.plugins.auth.accounts.domain.sessions import SessionAttributes
from sincpro_framework.plugins.auth.common.adapters.key_value import KeyValueStoreMixin
from sincpro_framework.plugins.auth.common.infrastructure.digests import digest

MIN_TTL = timedelta(seconds=1)
"""The shortest anything is stored — what is saved always expires."""


class KeyValueSessionAttributes(KeyValueStoreMixin, SessionAttributes):
    """What sessions hold, on a `KeyValueStore`, one key per session."""

    warn_when_unshared = True

    def __init__(
        self, store: KeyValueStore | None = None, prefix: str = "sincpro:auth:session"
    ) -> None:
        """`store` pins one instead of the running context's."""
        self._init_key_value_store(store, prefix)

    def _key(self, session: str) -> str:
        return f"{self.prefix}:attributes:{digest(session)}"

    def _encoded(self, values: Mapping[str, Any]) -> bytes:
        return json.dumps(dict(values), sort_keys=True).encode()

    def save(self, session: str, values: Mapping[str, Any], ttl: timedelta) -> None:
        self.store().set(self._key(session), self._encoded(values), max(ttl, MIN_TTL))

    def find(self, session: str) -> dict[str, Any] | None:
        raw = self.store().get(self._key(session))
        return None if raw is None else json.loads(raw)

    def extend(self, session: str, ttl: timedelta) -> bool:
        """Context: a store with no expiry command of its own compares before it renews, and
        answers `False` when another writer won — which is not a session that ended."""
        lives = max(ttl, MIN_TTL)
        return self.store().touch(self._key(session), lives) or self.read_modify_write(
            self._key(session), lambda held: None if held is None else (held, lives)
        )

    def update(
        self,
        session: str,
        change: Callable[[Mapping[str, Any]], Mapping[str, Any]],
        ttl: timedelta,
    ) -> dict[str, Any] | None:
        """By compare-and-set on the session's key — one deleted meanwhile stays deleted."""
        changed: dict[str, Any] = {}

        def written(raw: bytes | None) -> tuple[bytes, timedelta] | None:
            nonlocal changed
            if raw is None:
                return None
            changed = dict(change(json.loads(raw)))
            return self._encoded(changed), max(ttl, MIN_TTL)

        return changed if self.read_modify_write(self._key(session), written) else None

    def delete(self, session: str) -> None:
        self.store().delete(self._key(session))


class InMemorySessionAttributes(KeyValueSessionAttributes):
    """What sessions hold, in this process — a test, a CLI, one replica."""

    def __init__(self, now: Callable[[], datetime] = partial(datetime.now, UTC)) -> None:
        super().__init__(InMemoryKeyValue(now=now))
