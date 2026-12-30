"""The tenancy ports read through a cache — what a busy service puts in front of the memberships
and the tenants it asks on every request.

    Tenancy(
        memberships=CachedMemberships(DatabaseMemberships(...)),             in this process, 30 s
        catalog=CachedTenantCatalog(DatabaseTenantCatalog(...), ttl=timedelta(minutes=1)),
    )
    CachedMemberships(..., cache=Cache(RedisKeyValue(redis), namespace="billing"))   every replica

Context: with no cache, a member taken out of a tenant — or a tenant suspended — is refused from the
next request on. Through one, at once when the change goes through the cached port (the built-in
use cases, `self.tenancy.put_tenant`, `join`, `leave`): it forgets what it changed — on every
replica when the cache's store is shared; a replica holding the entry in its own process answers
it until it expires. What another system writes behind the port is seen when the entry expires:
`ttl` is how long a revocation may wait. An administration read (`members_of`) is never cached.
"""

from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from sincpro_framework.data_layer.caching import CachePolicy, TimeToLive
from sincpro_framework.data_layer.caching.adapters.json_codec import JsonCodec
from sincpro_framework.data_layer.caching.services.cache import Cache
from sincpro_framework.plugins.tenancy.domain.catalog import (
    Tenant,
    TenantCatalog,
    TenantStatus,
)
from sincpro_framework.plugins.tenancy.domain.memberships import Membership, Memberships


class CachedMemberships(Memberships):
    """`memberships` read through `cache` for `ttl` — what a subject belongs to, asked once per
    expiry instead of once per request."""

    def __init__(
        self,
        memberships: Memberships,
        ttl: timedelta = timedelta(seconds=30),
        cache: Cache | None = None,
    ) -> None:
        self.memberships = memberships
        self.cache: Cache = cache or Cache()
        self.policy: CachePolicy[Any] = CachePolicy(freshness=TimeToLive(ttl=ttl))
        self.codec: JsonCodec[dict[str, Membership]] = JsonCodec(dict[str, Membership])

    def tenants_of(self, subject: str) -> Mapping[str, Membership]:
        held = self.cache.get_or_compute(
            ("tenancy.memberships", subject),
            lambda: dict(self.memberships.tenants_of(subject)),
            self.policy,
            self.codec,
        )
        return dict(held)

    def members_of(self, tenant: str) -> dict[str, str | None]:
        """Every subject of `tenant` — an administration read, asked of the port each time."""
        return self.memberships.members_of(tenant)

    def join(self, subject: str, tenant: str, role: str | None = None) -> None:
        """Joined through the port; what the subject belongs to forgotten at once."""
        self.memberships.join(subject, tenant, role)
        self.cache.invalidate(("tenancy.memberships", subject), self.codec)

    def leave(self, subject: str, tenant: str) -> None:
        """Left through the port; what the subject belongs to forgotten at once."""
        self.memberships.leave(subject, tenant)
        self.cache.invalidate(("tenancy.memberships", subject), self.codec)


class CachedTenantCatalog(TenantCatalog):
    """`catalog` read through `cache` for `ttl` — a tenant's record, the ids in a status, a
    company's branches."""

    def __init__(
        self,
        catalog: TenantCatalog,
        ttl: timedelta = timedelta(seconds=30),
        cache: Cache | None = None,
    ) -> None:
        self.catalog = catalog
        self.cache: Cache = cache or Cache()
        self.policy: CachePolicy[Any] = CachePolicy(freshness=TimeToLive(ttl=ttl))
        self.tenant_codec: JsonCodec[Tenant | None] = JsonCodec(Tenant | None)
        self.ids_codec: JsonCodec[list[str]] = JsonCodec(list[str])
        self.tenants_codec: JsonCodec[list[Tenant]] = JsonCodec(list[Tenant])

    def get(self, tenant_id: str) -> Tenant | None:
        return self.cache.get_or_compute(
            ("tenancy.tenant", tenant_id),
            lambda: self.catalog.get(tenant_id),
            self.policy,
            self.tenant_codec,
        )

    def ids(self, status: TenantStatus = TenantStatus.ACTIVE) -> list[str]:
        return list(
            self.cache.get_or_compute(
                ("tenancy.ids", status.value),
                lambda: self.catalog.ids(status),
                self.policy,
                self.ids_codec,
            )
        )

    def children(self, tenant_id: str) -> list[str]:
        return list(
            self.cache.get_or_compute(
                ("tenancy.children", tenant_id),
                lambda: self.catalog.children(tenant_id),
                self.policy,
                self.ids_codec,
            )
        )

    def descendants(self, tenant_id: str) -> list[Tenant]:
        return list(
            self.cache.get_or_compute(
                ("tenancy.descendants", tenant_id),
                lambda: self.catalog.descendants(tenant_id),
                self.policy,
                self.tenants_codec,
            )
        )

    def put(self, tenant: Tenant) -> None:
        """Written through the port, then everything it changed forgotten.

        1. The record as it was, asked of the port — the parent it hung from.
        2. Written.
        3. Its record, the ids of the status it left and the one it entered.
        Final: the branches of its old and new parent, and the subtree of every tenant above it
        — up either line, each walked once.
        """
        held = self.catalog.get(tenant.id)
        self.catalog.put(tenant)
        self.cache.invalidate(("tenancy.tenant", tenant.id), self.tenant_codec)
        for status in {tenant.status, *([held.status] if held is not None else [])}:
            self.cache.invalidate(("tenancy.ids", status.value), self.ids_codec)
        walked: set[str] = set()
        for above in {tenant.parent, None if held is None else held.parent} - {None}:
            self.cache.invalidate(("tenancy.children", above), self.ids_codec)
            while above is not None and above not in walked:
                walked.add(above)
                self.cache.invalidate(("tenancy.descendants", above), self.tenants_codec)
                found = self.catalog.get(above)
                above = None if found is None else found.parent
