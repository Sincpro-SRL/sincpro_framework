"""Tenancy in the application layer — what it says about itself and where it shows, as auth does:

- `tenancy.describe()`: each bus it is on, what each use case declared or gets, what each
  aggregate is partitioned by, and how a caller's tenant is judged — read without building a bus;
- `tenancy.find_problems()`: what would not work as declared, for a test to assert empty;
- the interceptor named after its bus in the introspection, and the decision on the use case's
  span (`sincpro.tenancy`);
- what a caller reads when refused: the next step and how to fix it.
"""

from dataclasses import dataclass

import pytest

from sincpro_framework import ApplicationService, DataTransferObject, Feature, UseFramework
from sincpro_framework.common.failures.problem import NextStep, problem_of
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Entity, EntityID
from sincpro_framework.ddd.criteria import Criteria
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.introspection import describe
from sincpro_framework.plugins.tenancy import (
    Shared,
    Tenancy,
    TenantNotAllowed,
    TenantRequired,
    WhenUndeclared,
)
from sincpro_framework.plugins.tenancy.adapters.memory import (
    InMemoryMemberships,
    InMemoryTenantCatalog,
)


@dataclass
class Customer(Entity):
    tenant_id: str | None = None


@dataclass
class Invoice(Entity):
    customer_id: EntityID[Customer] | None = None
    company_id: str | None = None


@dataclass
class Currency(Entity):
    tenant_id: str | None = None


class CommandIssue(DataTransferObject):
    pass


class QueryReport(DataTransferObject):
    pass


class CommandRemind(DataTransferObject):
    pass


class QueryHealth(DataTransferObject):
    pass


class ResponseCount(DataTransferObject):
    value: int


def billing(tenancy: Tenancy) -> UseFramework:
    bus = UseFramework("layer-billing", log_after_execution=False)
    bus.add_dependency("store", MemoryRepository())
    tenancy.on(bus)

    @bus.feature(CommandIssue)
    @tenancy.isolated
    class Issue(Feature):
        def execute(self, dto: CommandIssue) -> ResponseCount:
            return ResponseCount(value=self.store.count(Invoice, Criteria()).value)

    @bus.feature(QueryReport)
    @tenancy.without_tenant(reason="a consolidated report")
    class Report(Feature):
        def execute(self, dto: QueryReport) -> ResponseCount:
            return ResponseCount(value=self.store.count(Invoice, Criteria()).value)

    @bus.app_service(CommandRemind)
    @tenancy.each_tenant(concurrency=4)
    @tenancy.isolated
    class Remind(ApplicationService):
        def execute(self, dto: CommandRemind) -> None:
            return None

    @bus.feature(QueryHealth)
    class Health(Feature):
        def execute(self, dto: QueryHealth) -> ResponseCount:
            return ResponseCount(value=1)

    return bus


@pytest.fixture
def tenancy() -> Tenancy:
    tenancy = Tenancy(
        memberships=InMemoryMemberships({"ana": ["acme"]}),
        catalog=InMemoryTenantCatalog.of("acme", "globex"),
    )
    tenancy.discriminator(Invoice, field="company_id", refers_across=["customer_id"])
    tenancy.discriminator(Customer)
    tenancy.shared(Currency)
    return tenancy


# --- what it says about itself -----------------------------------------------------------------
def test_describe_says_what_each_use_case_declared_and_what_each_aggregate_is_partitioned_by(
    tenancy,
):
    billing(tenancy)

    described = tenancy.describe()

    assert described.buses == {"layer-billing": WhenUndeclared.ISOLATE}
    assert described.use_cases == {
        "layer-billing.CommandIssue": "isolated",
        "layer-billing.QueryReport": "across tenants: a consolidated report",
        "layer-billing.CommandRemind": "once per tenant (4 at a time, active) + isolated",
        "layer-billing.QueryHealth": "undeclared: isolated by the bus",
    }
    assert described.partitioned["Invoice"] == "company_id, refers across by customer_id"
    assert described.partitioned["Customer"] == "tenant_id"
    assert described.shared == ["Currency"]
    assert (described.memberships, described.catalog, described.cross_tenant) == (
        "InMemoryMemberships",
        "InMemoryTenantCatalog",
        False,
    )


def test_find_problems_is_empty_when_the_wiring_is_sound(tenancy):
    billing(tenancy)

    assert tenancy.find_problems() == []


def test_find_problems_names_what_would_not_work_as_declared():
    tenancy = Tenancy()
    assert tenancy.find_problems() == [
        "this Tenancy is on no bus: nothing resolves the tenant nor runs what is declared"
    ]

    tenancy.discriminator(Invoice, field="company", refers_across=["customer"])
    bus = UseFramework("layer-problems", log_after_execution=False)
    tenancy.on(bus)

    @bus.feature(QueryReport)
    @tenancy.isolated
    @tenancy.without_tenant(reason="a consolidated report")
    class Report(Feature):
        def execute(self, dto: QueryReport) -> None:
            return None

    @bus.app_service(CommandRemind)
    @tenancy.each_tenant
    class Remind(ApplicationService):
        def execute(self, dto: CommandRemind) -> None:
            return None

    @tenancy.isolated
    class Orphan(Feature):
        def execute(self, dto: QueryHealth) -> None:
            return None

    problems = tenancy.find_problems()

    assert problems == [
        "layer-problems.QueryReport declares across tenants: a consolidated report + isolated: "
        "across tenants wins, the rest never holds",
        "layer-problems.CommandRemind runs once per tenant and Tenancy has no catalog to list "
        "them",
        f"{Orphan.__module__}.{Orphan.__qualname__} declares tenancy but runs on no bus this "
        "Tenancy is on",
        "Invoice is partitioned by company, a field it does not hold",
        "Invoice refers across tenants by customer, which is no EntityID it holds",
    ]


def test_a_block_cannot_run_once_per_tenant(tenancy):
    with pytest.raises(ProgrammingError, match=r"self.tenancy.each\(run\)"):
        with tenancy.each_tenant():
            pass


# --- where it shows ----------------------------------------------------------------------------
def test_the_interceptor_is_named_after_its_bus_in_the_introspection(tenancy):
    bus = billing(tenancy)
    bus.build_root_bus()

    (interceptor,) = describe(bus, CommandIssue).interceptors
    assert interceptor.endswith("Tenancy.interceptor[layer-billing]")


def test_the_use_case_s_span_says_what_tenancy_decided(tenancy, otel_setup):
    bus = billing(tenancy)

    with bus.context({"tenant_id": "acme"}):
        bus(CommandIssue())
        bus(QueryReport())
        bus(QueryHealth())

    decided = {
        span.name: (span.attributes or {}).get("sincpro.tenancy")
        for span in otel_setup.get_finished_spans()
        if (span.attributes or {}).get("sincpro.tenancy")
    }
    assert set(decided.values()) == {
        "isolated",
        "across tenants: a consolidated report",
        "undeclared: isolated by the bus",
    }


# --- what a refused caller reads --------------------------------------------------------------
def test_a_refusal_says_the_next_step_and_how_to_fix_it():
    required = problem_of(TenantRequired("CommandIssue runs in one tenant and names none"))
    not_allowed = problem_of(TenantNotAllowed("ana is not a member of globex"))

    assert required.next_step is NextStep.FIX_REQUEST
    assert "name it" in required.guidance
    assert not_allowed.next_step is NextStep.ASK_FOR_ACCESS
    assert "ask for access" in not_allowed.guidance


def test_a_shared_aggregate_partitioned_by_its_base_is_described_as_shared():
    tenancy = Tenancy(shared=Shared.WHEN_EMPTY)
    tenancy.discriminator(Customer)

    assert tenancy.describe().partitioned == {
        "ExternalKey": "scope",
        "Customer": "tenant_id, shared when empty",
    }
