"""The ports of tenancy held in memory — for tests, for a service whose tenants are written in
its settings, and as the second implementation every port has."""

from collections.abc import Iterable, Mapping
from dataclasses import replace

from sincpro_framework.common.serialization import values_of
from sincpro_framework.plugins.tenancy.domain.catalog import (
    Tenant,
    TenantCatalog,
    TenantStatus,
)
from sincpro_framework.plugins.tenancy.domain.memberships import Membership, Memberships


class InMemoryTenantCatalog(TenantCatalog):
    """Tenants held in a dict.

    InMemoryTenantCatalog(Tenant("acme"), Tenant("globex", status=TenantStatus.SUSPENDED))
    InMemoryTenantCatalog.of("acme", "globex")       every one active
    """

    def __init__(self, *tenants: Tenant) -> None:
        """Placement and settings held as a database's catalog holds them — JSON."""
        self._tenants: dict[str, Tenant] = {
            one.id: replace(
                one,
                placement=values_of(dict(one.placement)),
                settings=values_of(dict(one.settings)),
            )
            for one in tenants
        }

    @staticmethod
    def of(*ids: str) -> "InMemoryTenantCatalog":
        """A catalog of active tenants, by id."""
        return InMemoryTenantCatalog(*(Tenant(one) for one in ids))

    def put(self, tenant: Tenant) -> None:
        """Adds the tenant, or replaces the one of the same id — a status change included; its
        placement and settings held as JSON, as a database's catalog holds them."""
        self._tenants[tenant.id] = replace(
            tenant,
            placement=values_of(dict(tenant.placement)),
            settings=values_of(dict(tenant.settings)),
        )

    def get(self, tenant_id: str) -> Tenant | None:
        return self._tenants.get(tenant_id)

    def ids(self, status: TenantStatus = TenantStatus.ACTIVE) -> list[str]:
        return [one.id for one in self._tenants.values() if one.status is status]

    def children(self, tenant_id: str) -> list[str]:
        return [one.id for one in self._tenants.values() if one.parent == tenant_id]

    def descendants(self, tenant_id: str) -> list[Tenant]:
        """Every tenant read once, whatever the number of companies they hang from."""
        under: dict[str | None, list[Tenant]] = {}
        for one in self._tenants.values():
            under.setdefault(one.parent, []).append(one)
        found: dict[str, Tenant] = {}
        pending = [tenant_id]
        while pending:
            for one in under.get(pending.pop(), ()):
                if one.id != tenant_id and one.id not in found:
                    found[one.id] = one
                    pending.append(one.id)
        return list(found.values())


class InMemoryMemberships(Memberships):
    """Memberships held in a dict.

    InMemoryMemberships({"ana": ["acme", "globex"], "bob": {"acme": "admin"}})
    """

    def __init__(
        self,
        memberships: Mapping[str, Iterable[str] | Mapping[str, str | None]] | None = None,
    ) -> None:
        self._by_subject: dict[str, dict[str, Membership]] = {}
        for subject, tenants in (memberships or {}).items():
            roles = tenants if isinstance(tenants, Mapping) else dict.fromkeys(tenants)
            for tenant, role in roles.items():
                self.join(subject, tenant, role)

    def join(self, subject: str, tenant: str, role: str | None = None) -> None:
        """Makes `subject` a member of `tenant`, with `role` — replacing the role it had there."""
        self._by_subject.setdefault(subject, {})[tenant] = Membership(tenant, role)

    def leave(self, subject: str, tenant: str) -> None:
        """Takes `subject` out of `tenant`."""
        self._by_subject.get(subject, {}).pop(tenant, None)

    def tenants_of(self, subject: str) -> Mapping[str, Membership]:
        return dict(self._by_subject.get(subject, {}))

    def members_of(self, tenant: str) -> dict[str, str | None]:
        """Every subject of `tenant`, with its role."""
        return {
            subject: held[tenant].role
            for subject, held in self._by_subject.items()
            if tenant in held
        }
