"""Several bounded contexts in one process, each with a `Tenancy` of its own — the layout the guide
gives (`domains/<bounded_context>/infrastructure/tenancy.py`), over one database.

A use case of one context called inside another context's execution inherits its caller's
decision, and is narrowed by what its own context partitions: the isolation learns the
discriminators of every context it passes through. Crossing tenants stays a decision about every
tenant, inherited as it is; what a use case declares still wins.
"""

from dataclasses import dataclass

import pytest
from structlog.testing import capture_logs

from sincpro_framework import BoundedContext, DataTransferObject, Feature
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Entity
from sincpro_framework.ddd.criteria import Criteria
from sincpro_framework.plugins.tenancy import Tenancy, WhenUndeclared
from sincpro_framework.plugins.tenancy.adapters.memory import InMemoryTenantCatalog

UNDECIDED = "a partitioned aggregate touched without a tenancy decision"


@dataclass
class Invoice(Entity):
    """Billing's — partitioned by billing's `Tenancy`."""

    tenant_id: str | None = None
    number: str = ""


@dataclass
class Stock(Entity):
    """Inventory's — partitioned by inventory's `Tenancy`."""

    tenant_id: str | None = None
    sku: str = ""


class ResponseCount(DataTransferObject):
    value: int


class QueryStock(DataTransferObject):
    pass


class QueryStockRequired(DataTransferObject):
    pass


class QueryStockIsolated(DataTransferObject):
    pass


class QueryInvoicesIsolated(DataTransferObject):
    pass


class QueryInvoicesUndeclared(DataTransferObject):
    pass


QUESTIONS: dict[str, type[DataTransferObject]] = {
    "undeclared": QueryStock,
    "required": QueryStockRequired,
    "isolated": QueryStockIsolated,
    "billing's, isolated": QueryInvoicesIsolated,
    "billing's, undeclared": QueryInvoicesUndeclared,
}


class QueryAskInventory(DataTransferObject):
    question: str


class QueryAskInventoryAcross(DataTransferObject):
    question: str


class QueryAskInventoryUndecided(DataTransferObject):
    question: str


def inventory(tenancy: Tenancy, store: MemoryRepository, when_undeclared: WhenUndeclared):
    bus = BoundedContext("contexts-inventory", log_after_execution=False)
    bus.add_dependency("store", store)
    tenancy.on(bus, when_undeclared=when_undeclared)

    @bus.feature(QueryStock)
    class StockCount(Feature):
        def execute(self, dto: QueryStock) -> ResponseCount:
            return ResponseCount(value=self.store.count(Stock, Criteria()).value)

    @bus.feature(QueryStockRequired)
    @tenancy.required
    class StockCountInATenant(Feature):
        def execute(self, dto: QueryStockRequired) -> ResponseCount:
            return ResponseCount(value=self.store.count(Stock, Criteria()).value)

    @bus.feature(QueryStockIsolated)
    @tenancy.isolated
    class StockCountIsolated(Feature):
        def execute(self, dto: QueryStockIsolated) -> ResponseCount:
            return ResponseCount(value=self.store.count(Stock, Criteria()).value)

    @bus.feature(QueryInvoicesIsolated)
    @tenancy.isolated
    class InvoicesIsolated(Feature):
        def execute(self, dto: QueryInvoicesIsolated) -> ResponseCount:
            return ResponseCount(value=self.store.count(Invoice, Criteria()).value)

    @bus.feature(QueryInvoicesUndeclared)
    class InvoicesUndeclared(Feature):
        def execute(self, dto: QueryInvoicesUndeclared) -> ResponseCount:
            return ResponseCount(value=self.store.count(Invoice, Criteria()).value)

    return bus


def billing(
    tenancy: Tenancy,
    store: MemoryRepository,
    inventory_bus: BoundedContext,
    when_undeclared: WhenUndeclared,
):
    bus = BoundedContext("contexts-billing", log_after_execution=False)
    bus.add_dependency("store", store)
    bus.add_dependency("inventory", inventory_bus)
    tenancy.on(bus, when_undeclared=when_undeclared)

    @bus.feature(QueryAskInventory)
    @tenancy.isolated
    class AskInventory(Feature):
        def execute(self, dto: QueryAskInventory) -> ResponseCount:
            return self.inventory(QUESTIONS[dto.question](), ResponseCount)

    @bus.feature(QueryAskInventoryAcross)
    @tenancy.without_tenant(reason="a consolidated report")
    class AskInventoryAcross(Feature):
        def execute(self, dto: QueryAskInventoryAcross) -> ResponseCount:
            return self.inventory(QUESTIONS[dto.question](), ResponseCount)

    @bus.feature(QueryAskInventoryUndecided)
    class AskInventoryUndecided(Feature):
        def execute(self, dto: QueryAskInventoryUndecided) -> ResponseCount:
            return self.inventory(QUESTIONS[dto.question](), ResponseCount)

    return bus


@pytest.fixture
def store() -> MemoryRepository:
    store = MemoryRepository()
    for tenant in ("acme", "globex"):
        store.add(Invoice(tenant_id=tenant, number=f"{tenant}-1"))
        store.add(Stock(tenant_id=tenant, sku=f"{tenant}-sku"))
    return store


def contexts(
    store: MemoryRepository, when_undeclared: WhenUndeclared = WhenUndeclared.ISOLATE
) -> BoundedContext:
    """Billing calling inventory — each context declaring only its own aggregate, both buses
    doing the same with what declares nothing."""
    catalog = InMemoryTenantCatalog.of("acme", "globex")
    billing_tenancy = Tenancy(catalog=catalog)
    billing_tenancy.discriminator(Invoice)
    inventory_tenancy = Tenancy(catalog=catalog)
    inventory_tenancy.discriminator(Stock)
    return billing(
        billing_tenancy,
        store,
        inventory(inventory_tenancy, store, when_undeclared),
        when_undeclared,
    )


def ask(bus: BoundedContext, dto: DataTransferObject) -> int:
    with bus.context({"tenant_id": "acme"}):
        return bus(dto, ResponseCount).value


@pytest.mark.parametrize("when_undeclared", list(WhenUndeclared))
def test_a_use_case_of_another_context_that_declares_nothing_is_narrowed_by_its_own(
    store, when_undeclared
):
    """Whatever its bus does with what declares nothing, a use case called inside an isolation
    inherits it — and the isolation knows what inventory partitions."""
    bus = contexts(store, when_undeclared)

    assert ask(bus, QueryAskInventory(question="undeclared")) == 1


def test_a_use_case_of_another_context_that_only_requires_a_tenant_is_narrowed_too(store):
    """`@tenancy.required` decides nothing about isolation: the caller's is inherited, knowing
    inventory's aggregates."""
    bus = contexts(store)

    assert ask(bus, QueryAskInventory(question="required")) == 1


def test_an_isolated_use_case_of_another_context_narrows_what_either_context_partitions(
    store,
):
    """Inventory's isolation, inside billing's, narrows its own aggregates and billing's — one
    database, two contexts' declarations."""
    bus = contexts(store)

    assert ask(bus, QueryAskInventory(question="isolated")) == 1
    assert ask(bus, QueryAskInventory(question="billing's, isolated")) == 1
    assert ask(bus, QueryAskInventory(question="billing's, undeclared")) == 1


def test_crossing_tenants_is_inherited_as_it_is_and_a_declaration_still_wins(store):
    """A caller that crosses tenants decided it for every tenant: what declares nothing reads them
    all; what declares its isolation is isolated."""
    bus = contexts(store, WhenUndeclared.ISOLATE)

    assert ask(bus, QueryAskInventoryAcross(question="undeclared")) == 2
    assert ask(bus, QueryAskInventoryAcross(question="isolated")) == 1


def test_the_watch_of_a_context_knows_what_every_context_it_passed_through_partitions(store):
    """Undecided in billing and undecided in inventory: inventory reading billing's aggregate
    without deciding is told, as reading its own would be."""
    bus = contexts(store, WhenUndeclared.WARN)

    with capture_logs() as logs:
        assert ask(bus, QueryAskInventoryUndecided(question="billing's, undeclared")) == 2

    warned = [one for one in logs if one["event"] == UNDECIDED]
    assert [(one["use_case"], one["aggregate"]) for one in warned] == [
        ("contexts-inventory.QueryInvoicesUndeclared", "Invoice")
    ]
