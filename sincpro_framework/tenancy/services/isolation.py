"""Isolation — the use case of working inside the tenant context: every read narrowed to the
selected tenants, every new record stamped with the active one, every write outside refused.
One use case; a decorator, a block and a repository view are doors to it.

    with isolated(discriminators, WhenMissing.RAISE):
        repository.search(Invoices)           the tenant's

Context: the tenant filter is applied to the execution, not to a store (`DataFilters.applied`):
it lives in the execution context, so the nearest scope decides — a block that crosses tenants
inside it reads them all, one isolated inside that is isolated again —, a nested Feature, a hook,
a thread or a task handed the context inherit it, and another service never receives it: the
tenant travels, the isolation is declared where the code runs. The scope is transparent: a write
to the context as a mapping inside it still lands on the call's scope.
"""

from collections.abc import Generator, Sequence
from contextlib import AbstractContextManager, contextmanager, nullcontext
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
    decided by hand never speaks for the use cases it calls; it knows what every bounded context
    it was applied in partitions, as the tenant filter does."""

    name = UNDECIDED_WATCH
    guards_writes = False

    def __init__(
        self,
        discriminators: Discriminators,
        use_case: str,
        warned: set[tuple[str, type]],
        inherited: Sequence[Discriminators] = (),
    ) -> None:
        self.known: tuple[Discriminators, ...] = tuple(
            dict.fromkeys((discriminators, *inherited))
        )
        """The discriminators of every bounded context this watch was applied in — the nearest
        first."""
        self.use_case = use_case
        self.warned = warned
        """What was logged already, shared by every execution of the bus."""
        self.by_hand: set[type] = set()
        """What this execution read with the tenant's condition written out
        (`tenancy.criteria`) — decided by hand."""

    def _noticed(self, aggregate: type, doing: str) -> None:
        if (self.use_case, aggregate) in self.warned or aggregate in self.by_hand:
            return
        if all(one.of(aggregate) is None for one in self.known) or decided():
            return
        self.warned.add((self.use_case, aggregate))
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


@contextmanager
def watched(
    discriminators: Discriminators, use_case: str, warned: set[tuple[str, type]]
) -> Generator[None]:
    """The block runs as written, `UndecidedWatch` observing it."""
    inherited = next(
        (
            one.known
            for one in DataFilterState.current().applied
            if isinstance(one, UndecidedWatch)
        ),
        (),
    )
    with DataFilters.applied(UndecidedWatch(discriminators, use_case, warned, inherited)):
        yield


def unwatched() -> AbstractContextManager[None]:
    """Context: a use case that declared something about tenants is no caller's to watch — nor is
    a condition it writes by hand theirs: the watch it inherited ends for it. Nothing is opened
    when no watch is on."""
    state = DataFilterState.current()
    if any(one.key == UNDECIDED_WATCH for one in state.applied):
        return DataFilters.disabled(UNDECIDED_WATCH)
    return nullcontext()


def decided_by_hand(aggregate: type) -> None:
    """Context: a read of `aggregate` with the tenant's condition written out is a decision — the
    watch of the execution in play says nothing of it."""
    for one in DataFilterState.current().applied:
        if isinstance(one, UndecidedWatch):
            one.by_hand.add(aggregate)


def extended(discriminators: Discriminators) -> AbstractContextManager[None]:
    """Context: a use case inherits the isolation its caller decided — and when the caller
    isolated it in another bounded context, the isolation learns what this one partitions, its
    `when_missing` kept: what each context declared is narrowed, whichever context's use case
    reads it. Nothing is opened when the isolation in play knows these discriminators already,
    when the caller crossed tenants, or outside an isolation."""
    for one in DataFilterState.current().applied:
        if isinstance(one, TenantFilter) and discriminators not in one.known:
            return DataFilters.applied(
                TenantFilter(discriminators, one.when_missing, one.known)
            )
    return nullcontext()


@contextmanager
def isolated(
    discriminators: Discriminators,
    when_missing: WhenMissing = WhenMissing.RAISE,
    up_front: bool = True,
) -> Generator[TenantContext]:
    """The block works inside the tenant context — refused before it starts when it names no
    tenant, unless what is missing reads the shared. Without `up_front`, the first partitioned
    aggregate touched with no tenant is what refuses. An isolation in play from another bounded
    context lends what it knows: both contexts' aggregates are narrowed."""
    tenants = TenantContext.of(use_context())
    if up_front:
        _refuse_unnamed(tenants, when_missing)
    inherited = next(
        (
            one.known
            for one in DataFilterState.current().applied
            if isinstance(one, TenantFilter)
        ),
        (),
    )
    with DataFilters.applied(TenantFilter(discriminators, when_missing, inherited)):
        yield tenants
