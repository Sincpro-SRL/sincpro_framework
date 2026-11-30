"""Isolation — the use case of working inside the tenant context: every read narrowed to the
selected tenants, every new record stamped with the active one, every write outside refused.
One use case; a decorator, a block and a repository view are doors to it.

    with isolated(discriminators, WhenMissing.RAISE):
        repository.search(Invoices)           the tenant's

Context: the tenant filter is applied to the execution, not to a store: it lives in the
execution context, so the nearest declaration decides — a block that crosses tenants inside it
reads them all, one isolated inside that is isolated again —, a nested Feature, a hook, a thread
or a task handed the context inherit it, and another service never receives it: the tenant
travels, the isolation is declared where the code runs. A whole execution is isolated on its own
node; a block by hand, in a scope of its own (`DataFilters.applied`).
"""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from sincpro_framework.context import use_context
from sincpro_framework.ddd.repositories.data_filters import (
    DataFilter,
    DataFilters,
    DataFilterState,
)
from sincpro_framework.sincpro_logger import logger
from sincpro_framework.tenancy.domain.discriminator import WhenMissing
from sincpro_framework.tenancy.domain.exceptions import TenantRequired
from sincpro_framework.tenancy.domain.tenant_context import TenantContext
from sincpro_framework.tenancy.services.discrimination import (
    TENANT_FILTER,
    Discriminators,
    TenantFilter,
)

UNDECIDED_WATCH = "tenant-undecided"
"""The name of the observer `WhenUndeclared.WARN` applies to a use case that declared nothing."""


def decided() -> bool:
    """Whether the execution in play already decided about tenants — isolated, or crossing them:
    what a bus isolated by default leaves alone, so a nested use case inherits its caller."""
    state = DataFilterState.current()
    return TENANT_FILTER in state.disabled or any(
        one.key == TENANT_FILTER for one in state.applied
    )


def skips(when_missing: WhenMissing) -> bool:
    """Whether a use case isolated with `when_missing` does not run here: it skips, and no
    tenant is named."""
    return when_missing is WhenMissing.SKIP and TenantContext.of(use_context()).is_empty


def _refuse_unnamed(tenants: TenantContext, when_missing: WhenMissing) -> None:
    """`TenantRequired` when no tenant is named — unless what is missing reads the shared; a
    block cannot skip its body, so `SKIP` reads as `RAISE` here."""
    if tenants.is_empty and when_missing is not WhenMissing.SHARED:
        raise TenantRequired(
            "this work is isolated in a tenant and the execution names none — name one "
            "(tenant_id), or cross tenants with without_tenant"
        )


class UndecidedWatch(DataFilter):
    """Context: an observer, never a filter — it narrows nothing and refuses nothing. A use case
    that declared nothing and reads, or creates, something partitioned without deciding — no
    isolation, no crossing, no condition written by hand — is logged once per use case and
    aggregate: the isolation it may have forgotten. One watch per execution, so what one
    decided by hand never speaks for the use cases it calls."""

    name = UNDECIDED_WATCH
    guards_writes = False

    def __init__(
        self, discriminators: Discriminators, use_case: str, told: set[tuple[str, type]]
    ) -> None:
        self.discriminators = discriminators
        self.use_case = use_case
        self.told = told
        """What was logged already, shared by every execution of the bus."""
        self.by_hand: set[type] = set()
        """What this execution read with the tenant's condition written out
        (`tenancy.criteria`) — decided by hand."""

    def _noticed(self, aggregate: type, doing: str) -> None:
        if (self.use_case, aggregate) in self.told or aggregate in self.by_hand:
            return
        if self.discriminators.of(aggregate) is None or decided():
            return
        self.told.add((self.use_case, aggregate))
        logger.warning(
            "a partitioned aggregate touched without a tenancy decision",
            use_case=self.use_case,
            aggregate=aggregate.__name__,
            doing=doing,
            remedy="@tenancy.isolated, with self.tenancy.isolated(), "
            "@tenancy.without_tenant(reason=...), or when_undeclared=WhenUndeclared.ISOLATE",
        )

    def criteria(self, aggregate: type) -> None:
        self._noticed(aggregate, "read")
        return None

    def stamp(self, record: Any) -> None:
        self._noticed(type(record), "created")


def watch_execution(
    discriminators: Discriminators, use_case: str, told: set[tuple[str, type]]
) -> None:
    """Context: the execution in play runs as written, `UndecidedWatch` observing it — written
    on the execution's own node, never a scope of its own: a write to the context as a mapping
    still lands on the call's scope, and the node ends with the execution."""
    watch = UndecidedWatch(discriminators, use_case, told)
    use_context().set(DataFilterState, DataFilterState.current().applying([watch]))


def isolate_execution(
    discriminators: Discriminators,
    when_missing: WhenMissing = WhenMissing.RAISE,
    up_front: bool = True,
) -> None:
    """Context: the execution in play isolated as a whole, on its own node as `watch_execution`
    is. Refused `up_front` when it names no tenant; otherwise the first partitioned aggregate
    it touches with no tenant is what refuses."""
    context = use_context()
    if up_front:
        _refuse_unnamed(TenantContext.of(context), when_missing)
    isolation = TenantFilter(discriminators, when_missing)
    context.set(DataFilterState, DataFilterState.current().applying([isolation]))


@contextmanager
def isolated(
    discriminators: Discriminators, when_missing: WhenMissing = WhenMissing.RAISE
) -> Generator[TenantContext]:
    """The block works inside the tenant context — refused before it starts when it names no
    tenant, unless what is missing reads the shared."""
    tenants = TenantContext.of(use_context())
    _refuse_unnamed(tenants, when_missing)
    with DataFilters.applied(TenantFilter(discriminators, when_missing)):
        yield tenants
