"""`SupportAccesses`: the support accesses open now, on a `KeyValueStore` — one in this process
by default, one every replica shares in production.

    Tenancy(memberships=..., support=SupportAccesses())                               one process
    Tenancy(memberships=..., support=SupportAccesses(RedisKeyValue.from_url(url)))     every replica

Context: an access lives in the store until it ends — the store's time to live forgets it then —
and one read past its end answers nothing, whatever the store still holds. Keys carry a digest of
the subject, never the subject as written (an email, often).
"""

import hashlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial

from sincpro_framework.data_layer.store import KeyValueStore
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.plugins.tenancy.domain.support import SupportAccess


class SupportAccesses:
    """Who is let into which tenant for support, why and until when."""

    def __init__(
        self,
        store: KeyValueStore | None = None,
        prefix: str = "sincpro:tenancy:support",
        now: Callable[[], datetime] = partial(datetime.now, UTC),
        longest: timedelta = timedelta(hours=8),
    ) -> None:
        """`store` — this process's when none is given; `prefix` before every key; `now` the
        clock an access's end is judged by; `longest` the most one access may last — a support
        access is a while, never a membership."""
        self.store: KeyValueStore = store or InMemoryKeyValue(now=now)
        self.prefix = prefix
        self.now = now
        self.longest = longest

    def _key(self, subject: str, tenant: str) -> str:
        """`<prefix>:<sha256 of subject>:<tenant>`."""
        return f"{self.prefix}:{hashlib.sha256(subject.encode()).hexdigest()}:{tenant}"

    def open(self, access: SupportAccess) -> None:
        """`access` held until it ends — another of the same subject in the same tenant replaced;
        nothing when it already ended."""
        left = access.until - self.now()
        if left > timedelta(0):
            self.store.set(
                self._key(access.subject, access.tenant),
                access.model_dump_json().encode(),
                left,
            )

    def find(self, subject: str, tenant: str) -> SupportAccess | None:
        """The access open for `subject` in `tenant` — none once it ended."""
        held = self.store.get(self._key(subject, tenant))
        if held is None:
            return None
        access = SupportAccess.model_validate_json(held)
        return access if access.until > self.now() else None

    def close(self, subject: str, tenant: str) -> None:
        """The access of `subject` in `tenant` ended now — nothing when there is none."""
        self.store.delete(self._key(subject, tenant))
