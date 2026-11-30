"""A resource per tenant — the silo and the bridge models: each customer's own database, Odoo,
bucket or client, built from where the catalog says its data lives (`Tenant.placement`).

    odoo = tenancy.per_tenant(lambda tenant: OdooClient(**tenant.placement))
    odoo.current                       the active tenant's client
    odoo.of("acme")                    acme's
    def repository_of(tenant: Tenant) -> Repository: ...
    repository = tenancy.per_tenant(repository_of).routed()
    repository.search(...)             the active tenant's database

Context: one instance per tenant and placement, the least recently used let go past
`max_tenants` (closed with `close`). A placement that changed builds anew on the next call; a
tenant the catalog does not hold active is refused. Building runs outside every other tenant's
way — a slow Odoo delays only its own tenant —, and a build may ask for another tenant's
resource (the bridge's shared database), never in a circle: refused, never stuck. Nothing about
who belongs where is held: only the resources. A resource several tenants share is closed once,
when none of them holds it any more. `close` may meet a resource another thread is still using —
a `Database`'s `engine.dispose()` lets the connections in use finish; a client's own close should
tolerate it.
"""

import json
import threading
import typing
from collections import OrderedDict
from collections.abc import Callable
from typing import Any, cast

from sincpro_framework.context import use_context
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.sincpro_logger import logger
from sincpro_framework.tenancy.domain.catalog import Tenant
from sincpro_framework.tenancy.domain.exceptions import TenantNotAllowed
from sincpro_framework.tenancy.services.resolution import Resolution


def _kind_of(build: Callable[..., Any]) -> type | None:
    """The class `build` says it answers — itself when it is a class, else its return
    annotation; `None` when it says nothing (a lambda)."""
    if isinstance(build, type):
        return build
    try:
        answered = typing.get_type_hints(build).get("return")
    except (NameError, TypeError):
        return None
    return answered if isinstance(answered, type) else None


class Routed:
    """Stands for the active tenant's resource: every attribute is read from it when asked.

    Context: a transparent proxy — `isinstance` answers for the kind of resource it stands for
    (`EntityReads` asks for a repository), the `kind` its `PerTenant` was given or read from
    `build`, never building one to answer it. Outside a tenant, reading an attribute is
    `TenantRequired`: there is no resource to read it from. What Python asks of the object
    itself — a special name such as `__deepcopy__`, or a dependency container's
    `__IS_PROVIDER__` — is never routed, and a copy is the same stand-in."""

    def __init__(self, per_tenant: "PerTenant[Any]") -> None:
        self._per_tenant = per_tenant

    @property
    def __class__(self) -> type:  # type: ignore[override]
        return self._per_tenant.kind or Routed

    def __getattr__(self, name: str) -> Any:
        if name == "_per_tenant" or (name.startswith("__") and name.endswith("__")):
            raise AttributeError(name)
        return getattr(self._per_tenant.current, name)

    def __copy__(self) -> "Routed":
        return self

    def __deepcopy__(self, memo: dict[int, Any]) -> "Routed":
        return self


class PerTenant[T]:
    """One `T` per tenant, built by `build` from the tenant's record."""

    def __init__(
        self,
        build: Callable[[Tenant], T],
        resolution: Resolution,
        max_tenants: int = 256,
        close: Callable[[T], Any] | None = None,
        kind: type | None = None,
    ) -> None:
        """`kind` is the class of what `build` answers — what a routed stand-in reports to
        `isinstance`; read from `build` when not given (a class, or its return annotation).
        Unknown, the stand-in reports itself, whatever was built — the answer never depends on
        the order of calls."""
        if max_tenants < 1:
            raise ProgrammingError(
                f"per_tenant holds at least one tenant's resource, not {max_tenants}"
            )
        self._build = build
        self._resolution = resolution
        self.max_tenants = max_tenants
        self._close = close
        self.kind = kind or _kind_of(build)
        self._held: OrderedDict[str, tuple[str, T]] = OrderedDict()
        self._changed = threading.Condition()
        self._building: dict[str, int] = {}
        """The thread building each tenant's resource, while it builds it."""
        self._waiting: dict[int, str] = {}
        """The tenant each thread waits for another to build."""

    def _closed(self, resource: T) -> None:
        """`resource` closed — a close that raises is logged, never stopping the call that let
        it go nor the other closes."""
        if self._close is None:
            return
        try:
            self._close(resource)
        except Exception:  # noqa: BLE001 - the resource is let go either way
            logger.exception("closing a tenant's resource failed")

    def _record(self, tenant: str) -> Tenant:
        """The tenant's record — the one this execution entered, in whichever status the code
        entered it (setting it up, taking it down); else refused when the catalog does not serve
        it."""
        context = use_context()
        entered = self._resolution.validated_record(context, tenant)
        if entered is not None:
            return entered
        record = self._resolution.record_of(context, tenant)
        if self._resolution.catalog is not None and (record is None or not record.is_active):
            state = "unknown" if record is None else record.status.value
            raise TenantNotAllowed(f"the tenant {tenant!r} is {state}")
        return record or Tenant(tenant)

    def _found(self, tenant: str, placed: str) -> T | None:
        """The resource held for `tenant` at this placement — under `_changed`."""
        held = self._held.get(tenant)
        if held is None or held[0] != placed:
            return None
        self._held.move_to_end(tenant)
        return held[1]

    def _overflow(self) -> int:
        return max(0, len(self._held) - self.max_tenants)

    def _released(self, gone: list[T]) -> list[T]:
        """Of what was let go, what no tenant still holds — each once: a resource the bridge
        shares is closed when the last tenant holding it lets it go. Under `_changed`."""
        held = {id(one[1]) for one in self._held.values()}
        return list({id(one): one for one in gone if id(one) not in held}.values())

    def _stored(self, tenant: str, placed: str, resource: T) -> list[T]:
        """Holds `resource` for `tenant` — under `_changed` — and answers what is let go: the
        resource of a placement that changed, and the least recently used past the bound."""
        previous = self._held.pop(tenant, None)
        self._held[tenant] = (placed, resource)
        gone = [] if previous is None else [previous[1]]
        gone += [self._held.popitem(last=False)[1][1] for _ in range(self._overflow())]
        return self._released(gone)

    def _refuse_circle(self, tenant: str) -> None:
        """`ProgrammingError` when waiting for `tenant`'s build would never end: that build
        waits — itself, or through other tenants' builds — on this thread's. Under `_changed`.
        """
        me = threading.get_ident()
        asked: str | None = tenant
        seen: set[str] = set()
        while asked is not None and asked not in seen:
            seen.add(asked)
            builder = self._building.get(asked)
            if builder is None:
                return
            if builder == me:
                raise ProgrammingError(
                    f"{tenant!r}'s resource was asked for by a build it waits on — a build "
                    "may ask for another tenant's resource, never in a circle"
                )
            asked = self._waiting.get(builder)

    def of(self, tenant: str) -> T:
        """`tenant`'s resource — built from its record the first time, again when its placement
        changed.

        1. Held at this placement: answered.
        2. Another thread building it: waited for — `ProgrammingError` when that build waits,
           itself or through others, on this thread's.
        3. Built by this thread holding no lock — another tenant never waits on it; a build
           that raises leaves it to the next thread that asks.
        Final: held, what it replaced or pushed out closed.
        """
        record = self._record(tenant)
        placed = json.dumps(dict(record.placement), sort_keys=True, default=str)
        me = threading.get_ident()
        with self._changed:
            try:
                while (found := self._found(tenant, placed)) is None and (
                    tenant in self._building
                ):
                    self._refuse_circle(tenant)
                    self._waiting[me] = tenant
                    self._changed.wait()
            finally:
                self._waiting.pop(me, None)
            if found is not None:
                return found
            self._building[tenant] = me
        gone: list[T] = []
        try:
            resource = self._build(record)
            with self._changed:
                gone = self._stored(tenant, placed, resource)
        finally:
            with self._changed:
                del self._building[tenant]
                self._changed.notify_all()
        for one in gone:
            self._closed(one)
        return resource

    @property
    def current(self) -> T:
        """The active tenant's resource — the tenant validated first, on a bus `on(...)` never
        reached too; `TenantRequired` when the execution names none."""
        context = use_context()
        tenants = self._resolution.resolved(context)
        self._resolution.refuse_without_active(context, tenants, "a resource per tenant")
        return self.of(cast(str, tenants.active))

    def forget(self, tenant: str | None = None) -> None:
        """Lets go of `tenant`'s resource — every one when none is named — closing it."""
        with self._changed:
            names = list(self._held) if tenant is None else [tenant]
            gone = self._released(
                [self._held.pop(one)[1] for one in names if one in self._held]
            )
        for one in gone:
            self._closed(one)

    def routed(self) -> T:
        """An object that stands for the active tenant's resource wherever a `T` is expected —
        what a bus is given as its `repository` when every customer has a database of its own.
        """
        return cast(T, Routed(self))

    def __len__(self) -> int:
        return len(self._held)
