"""`KeyValueActiveTenants`: the tenant each session works in, on the running context's store —
Redis when the bus stores its context there —, and `InMemoryActiveTenants`, in this process.

    KeyValueActiveTenants()                                 each session its own
    KeyValueActiveTenants(by=RememberedBy.SUBJECT)          the person's, on every device
    KeyValueActiveTenants(RedisKeyValue.from_url(url))      a store given

Context: one small value per session that chose, living `ttl` from the last choice. The keys carry
a digest of the session or the subject, never either as written.
"""

import hashlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from functools import partial

from sincpro_framework.context import StoreSection
from sincpro_framework.context.entrypoint.resolution import current_store, key_value_store_of
from sincpro_framework.data_layer.store import KeyValueStore
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.plugins.tenancy.domain import exceptions
from sincpro_framework.plugins.tenancy.domain.active_tenants import ActiveTenants


class RememberedBy(StrEnum):
    """Whose choice is remembered."""

    SESSION = "session"
    """Each session its own: two devices of one person work in two tenants."""
    SUBJECT = "subject"
    """The person's: the last one chosen, wherever they sign in — and what a credential of no
    session needs."""


class KeyValueActiveTenants(ActiveTenants):
    """Active tenants on a `KeyValueStore`."""

    def __init__(
        self,
        store: KeyValueStore | None = None,
        by: RememberedBy = RememberedBy.SESSION,
        ttl: timedelta = timedelta(days=30),
        prefix: str = "sincpro:tenancy:active",
    ) -> None:
        """`store` — the running context's when none is given, resolved at every call; `by` whose
        choice it is; `ttl` how long one is remembered — give it the life of the sessions."""
        self._store = store
        self.by = by
        self.ttl = ttl
        self.prefix = prefix

    def store(self) -> KeyValueStore:
        """The store given, else the one the running context saves auth on."""
        return self._store or key_value_store_of(current_store(StoreSection.AUTH))

    def _key(self, subject: str, session: str | None) -> str | None:
        """`<prefix>:<session or subject>:<sha256>` — `None` by session, without one."""
        named = subject if self.by is RememberedBy.SUBJECT else session
        if not named:
            return None
        return f"{self.prefix}:{self.by.value}:{hashlib.sha256(named.encode()).hexdigest()}"

    def find(self, subject: str, session: str | None) -> str | None:
        """The tenant chosen last — `None` when none was, or it lapsed."""
        key = self._key(subject, session)
        held = None if key is None else self.store().get(key)
        return None if held is None else held.decode()

    def save(self, subject: str, session: str | None, tenant: str) -> None:
        """`tenant` remembered for `ttl` — `TenantNotAllowed` by session for a credential that
        has none."""
        key = self._key(subject, session)
        if key is None:
            raise exceptions.TenantNotAllowed(
                "this credential has no session to move to another tenant: sign in to have one"
            )
        self.store().set(key, tenant.encode(), self.ttl)


class InMemoryActiveTenants(KeyValueActiveTenants):
    """Active tenants in this process — a test, one replica."""

    def __init__(
        self,
        by: RememberedBy = RememberedBy.SESSION,
        ttl: timedelta = timedelta(days=30),
        now: Callable[[], datetime] = partial(datetime.now, UTC),
    ) -> None:
        super().__init__(InMemoryKeyValue(now=now), by, ttl)
