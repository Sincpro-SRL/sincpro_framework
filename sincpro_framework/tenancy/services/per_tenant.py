"""A resource per tenant — the silo and the bridge models: each customer's own database, Odoo,
bucket or client, built from where the catalog says its data lives (`Tenant.placement`).

    odoo = tenancy.per_tenant(lambda tenant: OdooClient(**tenant.placement))
    odoo.current                       the active tenant's client
    odoo.of("acme")                    acme's
    repository = tenancy.per_tenant(lambda t: Repository(Database(t.placement["url"]))).routed()
    repository.search(...)             the active tenant's database

Context: one instance per tenant and placement, the least recently used let go past
`max_tenants` (closed with `close`). A placement that changed builds anew on the next call; a
tenant the catalog does not hold active is refused. Nothing about who belongs where is held:
only the resources. `close` may meet a resource another thread is still using — a `Database`'s
`engine.dispose()` lets the connections in use finish; a client's own close should tolerate it.
"""

import json
import threading
from collections import OrderedDict
from collections.abc import Callable
from typing import Any, cast

from sincpro_framework.context import use_context
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.tenancy.domain.catalog import Tenant
from sincpro_framework.tenancy.domain.exceptions import TenantNotAllowed, TenantRequired
from sincpro_framework.tenancy.domain.tenant_context import TenantContext
from sincpro_framework.tenancy.services.resolution import Resolution


class Routed:
    """Stands for the active tenant's resource: every attribute is read from it when asked.

    Context: a transparent proxy — `isinstance` answers for the resource, so a use case that
    checks what it was given (`EntityReads` asks for a repository) accepts it; with no active
    tenant it is only itself."""

    def __init__(self, per_tenant: "PerTenant[Any]") -> None:
        self._per_tenant = per_tenant

    @property
    def __class__(self) -> type:  # type: ignore[override]
        if TenantContext.of(use_context()).active is None:
            return Routed
        return type(self._per_tenant.current)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._per_tenant.current, name)


class PerTenant[T]:
    """One `T` per tenant, built by `build` from the tenant's record."""

    def __init__(
        self,
        build: Callable[[Tenant], T],
        resolution: Resolution,
        max_tenants: int = 256,
        close: Callable[[T], Any] | None = None,
    ) -> None:
        if max_tenants < 1:
            raise ProgrammingError(
                f"per_tenant holds at least one tenant's resource, not {max_tenants}"
            )
        self._build = build
        self._resolution = resolution
        self.max_tenants = max_tenants
        self._close = close
        self._held: OrderedDict[str, tuple[str, T]] = OrderedDict()
        self._lock = threading.Lock()

    def _closed(self, resource: T) -> None:
        if self._close is not None:
            self._close(resource)

    def _overflow(self) -> int:
        return max(0, len(self._held) - self.max_tenants)

    def of(self, tenant: str) -> T:
        """`tenant`'s resource — built from its record the first time, again when its placement
        changed."""
        record = self._resolution.record_of(use_context(), tenant)
        if self._resolution.catalog is not None and (record is None or not record.is_active):
            state = "unknown" if record is None else record.status.value
            raise TenantNotAllowed(f"the tenant {tenant!r} is {state}")
        record = record or Tenant(tenant)
        placed = json.dumps(dict(record.placement), sort_keys=True, default=str)
        with self._lock:
            held = self._held.get(tenant)
            if held is not None and held[0] == placed:
                self._held.move_to_end(tenant)
                return held[1]
            resource = self._build(record)
            self._held[tenant] = (placed, resource)
            self._held.move_to_end(tenant)
            evicted = [self._held.popitem(last=False)[1][1] for _ in range(self._overflow())]
        if held is not None:
            self._closed(held[1])
        for one in evicted:
            self._closed(one)
        return resource

    @property
    def current(self) -> T:
        """The active tenant's resource — `TenantRequired` when the execution names none."""
        active = TenantContext.of(use_context()).active
        if active is None:
            raise TenantRequired(
                "a resource per tenant is asked and this execution names no active tenant"
            )
        return self.of(active)

    def forget(self, tenant: str | None = None) -> None:
        """Lets go of `tenant`'s resource — every one when none is named — closing it."""
        with self._lock:
            names = list(self._held) if tenant is None else [tenant]
            gone = [self._held.pop(one)[1] for one in names if one in self._held]
        for one in gone:
            self._closed(one)

    def routed(self) -> T:
        """An object that stands for the active tenant's resource wherever a `T` is expected —
        what a bus is given as its `repository` when every customer has a database of its own.
        """
        return cast(T, Routed(self))

    def __len__(self) -> int:
        return len(self._held)
