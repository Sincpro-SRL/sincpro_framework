"""Isolation — the use case of working inside the tenant context: every read narrowed to the
selected tenants, every new record stamped with the active one, every write outside refused.
One use case; a decorator, a block, a repository view and a condition written out are doors to it.

    with isolated_in(resolution, discriminators):
        repository.search(Invoices)           the tenant's

Context: the tenant filter is applied to the execution, not to a store (`DataFilters.applied`):
it lives in the execution context, so the nearest scope decides — a block that crosses tenants
inside it reads them all, one isolated inside that is isolated again —, a nested Feature, a hook,
a thread or a task handed the context inherit it, and another service never receives it: the
tenant travels, the isolation is declared where the code runs. The scope is transparent: a write
to the context as a mapping inside it still lands on the call's scope. An execution may pass
through several bounded contexts, each with a `Tenancy` of its own: the isolation knows what each
of them partitions.
"""

from collections.abc import Generator, Sequence
from contextlib import AbstractContextManager, contextmanager, nullcontext
from typing import Any

from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.ddd.criteria import Criteria
from sincpro_framework.ddd.repositories.data_filters import (
    DataFilter,
    DataFilters,
    DataFilterState,
)
from sincpro_framework.plugins.tenancy.domain import exceptions
from sincpro_framework.plugins.tenancy.domain.discriminator import WhenMissing
from sincpro_framework.plugins.tenancy.domain.tenant_context import TenantContext
from sincpro_framework.plugins.tenancy.services.discrimination import (
    TENANT_FILTER,
    Discriminators,
    TenantFilter,
)
from sincpro_framework.plugins.tenancy.services.resolution import Resolution
from sincpro_framework.sincpro_logger import logger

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


def tenant_criteria(
    discriminators: Discriminators,
    tenants: TenantContext,
    aggregate: type,
    criteria: Criteria,
) -> Criteria:
    """`criteria` with the tenant's condition AND-ed — the isolation written out, for a read of
    the project's own; as given for an aggregate not partitioned. A decision: the watch of the
    execution in play says nothing of `aggregate` from now on."""
    scope = discriminators.criteria(aggregate, tenants, WhenMissing.RAISE)
    for one in DataFilterState.current().applied:
        if isinstance(one, UndecidedWatch):
            one.by_hand.add(aggregate)
    return criteria if scope is None else scope.merged_with(criteria)


@contextmanager
def isolated(
    discriminators: Discriminators,
    when_missing: WhenMissing = WhenMissing.RAISE,
    up_front: bool = True,
) -> Generator[TenantContext]:
    """The block works inside the tenant context — refused before it starts when it names no
    tenant, unless what is missing reads the shared; a block cannot skip its own body, so `SKIP`
    refuses here as `RAISE` does. Without `up_front`, the first partitioned aggregate touched
    with no tenant is what refuses. An isolation in play from another bounded context lends what
    it knows: both contexts' aggregates are narrowed."""
    tenants = TenantContext.of(use_context())
    if up_front and tenants.is_empty and when_missing is not WhenMissing.SHARED:
        raise exceptions.TenantRequired(
            "this work is isolated in a tenant and the execution names none — name one "
            "(tenant_id), or cross tenants with without_tenant"
        )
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


@contextmanager
def isolated_in(
    resolution: Resolution,
    discriminators: Discriminators,
    when_missing: WhenMissing = WhenMissing.RAISE,
    up_front: bool = True,
) -> Generator[TenantContext]:
    """`isolated`, over the tenant context validated first — on a bus `tenancy.on(...)` never
    reached too. Outside an execution, where resolution writes nothing, the block opens a scope
    that names what it resolved."""
    context = use_context()
    tenants = resolution.resolved(context)
    if tenants == TenantContext.of(context):
        with isolated(discriminators, when_missing, up_front) as isolating:
            yield isolating
        return
    named = {
        ContextKey.TENANT_ID: tenants.active,
        ContextKey.TENANT_IDS: list(tenants.selected),
    }
    with (
        context.scoped(named),
        isolated(discriminators, when_missing, up_front) as isolating,
    ):
        yield isolating
