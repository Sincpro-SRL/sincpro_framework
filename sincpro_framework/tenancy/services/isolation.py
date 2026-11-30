"""Isolation — the use case of working inside the tenant context: every read narrowed to the
selected tenants, every new record stamped with the active one, every write outside answered as
not found. One use case; a decorator, a block and a repository view are doors to it.

    with isolated(discriminators, WhenMissing.RAISE):
        repository.search(Invoices)           the tenant's

Context: the tenant filter is applied to the execution, not to a store (`DataFilters.applied`):
it lives in the execution context, so the nearest scope decides — a block that crosses tenants
inside it reads them all, one isolated inside that is isolated again —, a nested Feature, a hook,
a thread or a task handed the context inherit it, and another service never receives it: the
tenant travels, the isolation is declared where the code runs.
"""

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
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


@dataclass(frozen=True)
class ScopedByHand:
    """The aggregates an execution read with the tenant's condition written out
    (`tenancy.criteria`) — a typed key of the execution context: such a read decided by hand.
    """

    aggregates: frozenset[type] = frozenset()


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
    aggregate: the isolation it may have forgotten."""

    name = UNDECIDED_WATCH
    guards_writes = False

    def __init__(
        self, discriminators: Discriminators, use_case: str, told: set[tuple[str, type]]
    ) -> None:
        self.discriminators = discriminators
        self.use_case = use_case
        self.told = told
        """What was logged already, shared by every execution of the bus."""

    def _noticed(self, aggregate: type, doing: str) -> None:
        if (self.use_case, aggregate) in self.told:
            return
        if self.discriminators.of(aggregate) is None or decided():
            return
        by_hand = use_context().get(ScopedByHand)
        if isinstance(by_hand, ScopedByHand) and aggregate in by_hand.aggregates:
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


@contextmanager
def watched(
    discriminators: Discriminators, use_case: str, told: set[tuple[str, type]]
) -> Generator[None]:
    """The block runs as written, `UndecidedWatch` observing it."""
    with DataFilters.applied(UndecidedWatch(discriminators, use_case, told)):
        yield


@contextmanager
def isolated(
    discriminators: Discriminators,
    when_missing: WhenMissing = WhenMissing.RAISE,
    up_front: bool = True,
) -> Generator[TenantContext]:
    """The block works inside the tenant context.

    1. No tenant named, refused `up_front`: `TenantRequired` — unless what is missing reads the
       shared; a block cannot skip its body, so `SKIP` reads as `RAISE` here.
    Final: the tenant filter applied to the execution for the block — without `up_front`, the
       first partitioned aggregate touched with no tenant is what refuses.
    """
    tenants = TenantContext.of(use_context())
    if up_front and tenants.is_empty and when_missing is not WhenMissing.SHARED:
        raise TenantRequired(
            "this work is isolated in a tenant and the execution names none — name one "
            "(tenant_id), or cross tenants with without_tenant"
        )
    with DataFilters.applied(TenantFilter(discriminators, when_missing)):
        yield tenants
