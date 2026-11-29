"""The tenant catalog — the registry of tenants a service knows (Azure's *tenant catalog*): who
exists, where it stands in its lifecycle, where its data lives, how it is configured, and which
tenant it belongs under.

    catalog.get("acme")            ->  Tenant(id="acme", status=TenantStatus.ACTIVE)
    catalog.ids()                  ->  ["acme", "globex"]       the active ones
    catalog.children("acme")       ->  ["acme-norte", "acme-sur"]
    catalog.descendants("acme")    ->  [Tenant("acme-norte"), Tenant("acme-sur"), …]   any depth

A port: a table, an Odoo of its own or a control plane answers it with its own adapter;
`InMemoryTenantCatalog` and `DatabaseTenantCatalog` ship.
"""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from pydantic_core import to_jsonable_python


def as_json(values: Mapping[str, Any]) -> dict[str, Any]:
    """`values` as a JSON store holds them — what is not JSON as its text — so every catalog,
    the one in memory included, hands back the same.

        as_json({"limit": Decimal("100.5"), "since": date(2026, 1, 1)})
            ->  {"limit": "100.5", "since": "2026-01-01"}
    """
    return to_jsonable_python(dict(values), fallback=str)


class TenantStatus(StrEnum):
    """Where a tenant stands in its lifecycle — the technical state, apart from any commercial one."""

    PROVISIONING = "provisioning"
    """Being set up: its data is not ready to be served."""
    ACTIVE = "active"
    SUSPENDED = "suspended"
    """Kept, and served to nobody until it is reactivated."""
    OFFBOARDED = "offboarded"
    """Gone or leaving: its data is retained or deleted, never served."""


@dataclass(frozen=True)
class Tenant:
    """One tenant as the catalog knows it."""

    id: str
    name: str = ""
    status: TenantStatus = TenantStatus.ACTIVE
    parent: str | None = None
    """The tenant it belongs under — a branch's company, a reseller's customer."""
    placement: Mapping[str, Any] = field(default_factory=dict)
    """Where its data lives, as the project describes it — a database URL, a schema, an Odoo, a
    region — read by `tenancy.per_tenant(build)`."""
    settings: Mapping[str, Any] = field(default_factory=dict)
    """How it is configured — a fiscal series, a mail sender, a plan's limits — read typed with
    `self.tenancy.settings(Shape)`. Placement and settings are JSON: what is not — a `Decimal`,
    a date — a catalog stores as its text, and the typed read gives it back."""

    @property
    def is_active(self) -> bool:
        """Whether it is served."""
        return self.status is TenantStatus.ACTIVE


class TenantCatalog(ABC):
    """The tenants a service knows. `get` and `ids` are the whole contract to read it; `put` is
    what a catalog the service itself administers adds, `children` what a hierarchy needs."""

    @abstractmethod
    def get(self, tenant_id: str) -> Tenant | None:
        """The tenant, or `None` when the catalog does not know it."""

    @abstractmethod
    def ids(self, status: TenantStatus = TenantStatus.ACTIVE) -> list[str]:
        """The ids of the tenants in `status` — what a job run per tenant iterates."""

    def children(self, tenant_id: str) -> list[str]:
        """The tenants directly under `tenant_id` — none for a catalog with no hierarchy."""
        return []

    def descendants(self, tenant_id: str) -> list[Tenant]:
        """Every tenant under `tenant_id`, at any depth and in any status — by `children` and
        `get` here; a catalog that can answer the whole subtree at once overrides it."""
        found: list[Tenant] = []
        pending = [tenant_id]
        walked = {tenant_id}
        while pending:
            for child in self.children(pending.pop()):
                record = self.get(child)
                if child in walked or record is None:
                    continue
                walked.add(child)
                found.append(record)
                pending.append(child)
        return found

    def put(self, tenant: Tenant) -> None:
        """Adds the tenant, or replaces the one of the same id — a status change included. A
        catalog another system owns (an identity provider, a control plane) answers it not."""
        raise NotImplementedError(
            f"{type(self).__name__} is read here, administered elsewhere"
        )
