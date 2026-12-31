"""What a project chooses explicitly, and what it does by hand through `self.tenancy`.

- `tenancy.on(bus, when_undeclared=...)`: what a use case that declares nothing gets — isolated,
  watched (the default) or left alone; what a use case declares, or a block opens, wins.
- The manual doors work the same inside any of them: switching tenant, crossing, the condition
  written by hand.
- Adding an entity with a tenant field nobody declared is told once; `shared(X)` says it is meant.
- A record created in another tenant is refused for what it is, not as missing.
- The code works in a tenant being set up or taken down by naming its status.
- A caller's tenant taken with nothing to validate it is told once.
"""

import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import pytest
from structlog.testing import capture_logs

from sincpro_framework import ApplicationService, BoundedContext, DataTransferObject, Feature
from sincpro_framework.context import ContextThread, EntrypointKind, use_context
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Entity
from sincpro_framework.ddd.criteria import Criteria
from sincpro_framework.ddd.exceptions import AggregateNotFound
from sincpro_framework.plugins.tenancy import (
    Tenancy,
    Tenant,
    TenantNotAllowed,
    TenantOwnedMixin,
    TenantRequired,
    TenantStatus,
    WhenUndeclared,
)
from sincpro_framework.plugins.tenancy.adapters.memory import (
    InMemoryMemberships,
    InMemoryTenantCatalog,
)

CALLER = EntrypointKind.REST
UNDECIDED = "a partitioned aggregate touched without a tenancy decision"
UNDECLARED_FIELD = "an aggregate with a tenant field nobody declared, read by every tenant"


@dataclass
class Invoice(TenantOwnedMixin, Entity):
    total: Decimal = Decimal("0")


@dataclass
class Currency(Entity):
    code: str = ""


@dataclass
class Note(Entity):
    tenant_id: str | None = None
    text: str = ""


class ResponseCount(DataTransferObject):
    value: int


class QueryCurrencies(DataTransferObject):
    pass


class QueryInvoices(DataTransferObject):
    pass


class QueryInvoicesByHand(DataTransferObject):
    pass


class QueryInvoicesInBlock(DataTransferObject):
    pass


class QueryInvoicesOf(DataTransferObject):
    tenant: str


class QueryEveryInvoice(DataTransferObject):
    pass


class QueryEveryInvoiceByHand(DataTransferObject):
    pass


class CommandCreate(DataTransferObject):
    tenant_id: str | None = None


def told(logs: Sequence[Mapping[str, Any]], event: str) -> list[Mapping[str, Any]]:
    return [one for one in logs if one["event"] == event]


def billing(
    tenancy: Tenancy,
    store: MemoryRepository,
    when_undeclared: WhenUndeclared | None = None,
) -> BoundedContext:
    bus = BoundedContext("explicit-billing", log_after_execution=False)
    bus.add_dependency("store", store)
    if when_undeclared is None:
        tenancy.on(bus)
    else:
        tenancy.on(bus, when_undeclared=when_undeclared)

    @bus.feature(QueryCurrencies)
    class Currencies(Feature):
        def execute(self, dto: QueryCurrencies) -> ResponseCount:
            return ResponseCount(value=self.store.count(Currency, Criteria()).value)

    @bus.feature(QueryInvoices)
    class Invoices(Feature):
        def execute(self, dto: QueryInvoices) -> ResponseCount:
            return ResponseCount(value=self.store.count(Invoice, Criteria()).value)

    @bus.feature(QueryInvoicesByHand)
    class InvoicesByHand(Feature):
        def execute(self, dto: QueryInvoicesByHand) -> ResponseCount:
            criteria = self.tenancy.criteria(Invoice, Criteria())
            return ResponseCount(value=self.store.count(Invoice, criteria).value)

    @bus.feature(QueryInvoicesInBlock)
    class InvoicesInBlock(Feature):
        def execute(self, dto: QueryInvoicesInBlock) -> ResponseCount:
            with self.tenancy.isolated():
                return ResponseCount(value=self.store.count(Invoice, Criteria()).value)

    @bus.feature(QueryInvoicesOf)
    class InvoicesOf(Feature):
        def execute(self, dto: QueryInvoicesOf) -> ResponseCount:
            with self.tenancy.with_tenant(dto.tenant), self.tenancy.isolated():
                return ResponseCount(value=self.store.count(Invoice, Criteria()).value)

    @bus.feature(QueryEveryInvoice)
    @tenancy.without_tenant(reason="consolidated report")
    class EveryInvoice(Feature):
        def execute(self, dto: QueryEveryInvoice) -> ResponseCount:
            return ResponseCount(value=self.store.count(Invoice, Criteria()).value)

    @bus.feature(QueryEveryInvoiceByHand)
    class EveryInvoiceByHand(Feature):
        def execute(self, dto: QueryEveryInvoiceByHand) -> ResponseCount:
            with self.tenancy.without_tenant(reason="consolidated report"):
                return ResponseCount(value=self.store.count(Invoice, Criteria()).value)

    @bus.feature(CommandCreate)
    class Create(Feature):
        def execute(self, dto: CommandCreate) -> ResponseCount:
            self.store.save(Invoice(tenant_id=dto.tenant_id, total=Decimal(1)))
            return ResponseCount(value=1)

    return bus


@pytest.fixture
def store() -> MemoryRepository:
    store = MemoryRepository()
    store.add(Currency(code="BOB"))
    store.add(Invoice(tenant_id="acme", total=Decimal(1)))
    store.add(Invoice(tenant_id="globex", total=Decimal(1)))
    return store


@pytest.fixture
def tenancy() -> Tenancy:
    return Tenancy(catalog=InMemoryTenantCatalog.of("acme", "globex"))


def _count(bus: BoundedContext, dto: DataTransferObject, context: dict | None = None) -> int:
    with bus.context(context or {}):
        return bus(dto, ResponseCount).value


# --- ISOLATE ----------------------------------------------------------------------------------
def test_isolate_runs_a_use_case_that_touches_nothing_partitioned_without_a_tenant(
    tenancy, store
):
    bus = billing(tenancy, store, WhenUndeclared.ISOLATE)

    assert _count(bus, QueryCurrencies()) == 1
    with pytest.raises(TenantRequired):
        _count(bus, QueryInvoices())
    assert _count(bus, QueryInvoices(), {"tenant_id": "acme"}) == 1


def test_isolate_refuses_a_partitioned_record_created_with_no_tenant(tenancy, store):
    bus = billing(tenancy, store, WhenUndeclared.ISOLATE)

    with pytest.raises(TenantRequired):
        _count(bus, CommandCreate())
    _count(bus, CommandCreate(), {"tenant_id": "acme"})
    assert {one.tenant_id for one in store.fetch_all(Invoice).items} == {"acme", "globex"}


def test_isolate_what_a_use_case_declares_or_opens_by_hand_wins(tenancy, store):
    bus = billing(tenancy, store, WhenUndeclared.ISOLATE)
    acme = {"tenant_id": "acme"}

    assert _count(bus, QueryEveryInvoice(), acme) == 2
    assert _count(bus, QueryEveryInvoiceByHand(), acme) == 2
    assert _count(bus, QueryInvoicesOf(tenant="globex"), acme) == 1


# --- ISOLATE, the default ---------------------------------------------------------------------
def test_isolate_is_what_a_bus_gets_when_it_says_nothing(tenancy, store):
    """What a person or an agent forgets to declare stays inside its tenant."""
    bus = billing(tenancy, store)

    assert _count(bus, QueryInvoices(), {"tenant_id": "acme"}) == 1
    assert _count(bus, QueryCurrencies()) == 1
    with pytest.raises(TenantRequired):
        _count(bus, QueryInvoices())


# --- WARN -------------------------------------------------------------------------------------
def test_warn_runs_as_written_and_tells_it_once(tenancy, store):
    bus = billing(tenancy, store, WhenUndeclared.WARN)

    with capture_logs() as logs:
        assert _count(bus, QueryInvoices(), {"tenant_id": "acme"}) == 2
        assert _count(bus, QueryInvoices(), {"tenant_id": "acme"}) == 2

    (warning,) = told(logs, UNDECIDED)
    assert warning["use_case"] == "explicit-billing.QueryInvoices"
    assert warning["aggregate"] == "Invoice"
    assert warning["doing"] == "read"


def test_warn_says_nothing_of_a_use_case_that_decided_by_hand(tenancy, store):
    bus = billing(tenancy, store, WhenUndeclared.WARN)
    acme = {"tenant_id": "acme"}

    with capture_logs() as logs:
        assert _count(bus, QueryInvoicesByHand(), acme) == 1
        assert _count(bus, QueryInvoicesInBlock(), acme) == 1
        assert _count(bus, QueryInvoicesOf(tenant="acme"), acme) == 1
        assert _count(bus, QueryEveryInvoiceByHand(), acme) == 2
        assert _count(bus, QueryCurrencies(), acme) == 1

    assert told(logs, UNDECIDED) == []


def test_warn_tells_a_partitioned_record_created_without_deciding(tenancy, store):
    bus = billing(tenancy, store, WhenUndeclared.WARN)

    with capture_logs() as logs:
        _count(bus, CommandCreate(), {"tenant_id": "acme"})

    (warning,) = told(logs, UNDECIDED)
    assert warning["doing"] == "created"
    assert None in {one.tenant_id for one in store.fetch_all(Invoice).items}


def test_ignore_runs_as_written_and_says_nothing(tenancy, store):
    bus = billing(tenancy, store, WhenUndeclared.IGNORE)

    with capture_logs() as logs:
        assert _count(bus, QueryInvoices(), {"tenant_id": "acme"}) == 2

    assert told(logs, UNDECIDED) == []


# --- what the bus does stays out of the way ---------------------------------------------------
class CommandRemember(DataTransferObject):
    pass


class QueryRemembered(DataTransferObject):
    pass


class ResponseRemembered(DataTransferObject):
    value: str | None = None


@pytest.mark.parametrize(
    "mode", [WhenUndeclared.WARN, WhenUndeclared.ISOLATE, WhenUndeclared.IGNORE]
)
def test_a_write_to_the_context_as_a_mapping_lands_on_the_call_s_scope(tenancy, store, mode):
    """`use_context()["k"] = v` means "for the whole call": whatever the bus does with a use case
    — watched, isolated, declared — what it writes reaches the next use case of the call."""
    bus = billing(tenancy, store, mode)

    @bus.feature(CommandRemember)
    @tenancy.isolated
    class Remember(Feature):
        def execute(self, dto: CommandRemember) -> None:
            use_context()["remembered"] = "isolated"

    @bus.feature(QueryRemembered)
    class Remembered(Feature):
        def execute(self, dto: QueryRemembered) -> ResponseRemembered:
            found = use_context().get("remembered")
            use_context()["remembered"] = f"{found}+undeclared"
            return ResponseRemembered(value=found)

    with bus.context({"tenant_id": "acme"}):
        bus(CommandRemember())
        assert bus(QueryRemembered(), ResponseRemembered).value == "isolated"
        assert use_context().get("remembered") == "isolated+undeclared"


class CountingContexts(InMemoryContexts):
    def __init__(self) -> None:
        super().__init__()
        self.saves = 0

    def save(self, key, values, ttl=None):  # noqa: ANN001
        self.saves += 1
        return super().save(key, values, ttl)


def _saves_per_execution(with_tenancy: bool) -> int:
    contexts = CountingContexts()
    bus = BoundedContext(f"explicit-saves-{with_tenancy}", log_after_execution=False)
    bus.store_context_in(contexts)
    if with_tenancy:
        tenancy = Tenancy()
        tenancy.discriminator(Invoice)
        tenancy.on(bus)

    @bus.feature(QueryCurrencies)
    class Ping(Feature):
        def execute(self, dto: QueryCurrencies) -> ResponseCount:
            return ResponseCount(value=0)

    with bus.context({"tenant_id": "acme"}):
        bus(QueryCurrencies())
        before = contexts.saves
        bus(QueryCurrencies())
        return contexts.saves - before


def test_tenancy_adds_no_write_to_a_shared_context_store():
    assert _saves_per_execution(with_tenancy=True) == _saves_per_execution(with_tenancy=False)


class QueryByHandThenUndeclared(DataTransferObject):
    pass


def test_a_condition_written_by_hand_speaks_for_its_own_execution_only(tenancy, store):
    bus = billing(tenancy, store, WhenUndeclared.WARN)

    @bus.app_service(QueryByHandThenUndeclared)
    class ByHandThenUndeclared(ApplicationService):
        def execute(self, dto: QueryByHandThenUndeclared) -> ResponseCount:
            self.tenancy.criteria(Invoice, Criteria())
            return self.feature_bus.execute(QueryInvoices(), ResponseCount)

    with capture_logs() as logs:
        assert _count(bus, QueryByHandThenUndeclared(), {"tenant_id": "acme"}) == 2

    assert [one["use_case"] for one in told(logs, UNDECIDED)] == [
        "explicit-billing.QueryInvoices"
    ]


class QueryRequiredByHand(DataTransferObject):
    pass


class QueryUndecidedThenRequired(DataTransferObject):
    pass


def test_a_declared_use_case_writing_by_hand_never_speaks_for_its_caller(tenancy, store):
    bus = billing(tenancy, store, WhenUndeclared.WARN)

    @bus.feature(QueryRequiredByHand)
    @tenancy.required
    class RequiredByHand(Feature):
        def execute(self, dto: QueryRequiredByHand) -> ResponseCount:
            criteria = self.tenancy.criteria(Invoice, Criteria())
            return ResponseCount(value=self.store.count(Invoice, criteria).value)

    @bus.app_service(QueryUndecidedThenRequired)
    class UndecidedThenRequired(ApplicationService):
        def execute(self, dto: QueryUndecidedThenRequired) -> ResponseCount:
            mine = self.feature_bus.execute(QueryRequiredByHand(), ResponseCount).value
            everyone = self.store.count(Invoice, Criteria()).value
            return ResponseCount(value=everyone * 10 + mine)

    with capture_logs() as logs:
        assert _count(bus, QueryUndecidedThenRequired(), {"tenant_id": "acme"}) == 21

    assert [one["use_case"] for one in told(logs, UNDECIDED)] == [
        "explicit-billing.QueryUndecidedThenRequired"
    ]


# --- what runs after a use case answered ------------------------------------------------------
class QueryAudit(DataTransferObject):
    pass


def test_what_runs_after_a_crossing_use_case_never_inherits_its_crossing(tenancy, store):
    """A completion listener runs once the report answered: the audit bus it calls isolates
    its undeclared use case in acme, as when called alone."""
    report = billing(tenancy, store)
    audit = BoundedContext("explicit-audit", log_after_execution=False)
    audit.add_dependency("store", store)
    tenancy.on(audit, when_undeclared=WhenUndeclared.ISOLATE)
    audited: list[int] = []

    @audit.feature(QueryAudit)
    class Audit(Feature):
        def execute(self, dto: QueryAudit) -> None:
            audited.append(self.store.count(Invoice, Criteria()).value)

    @report.on_completion
    def to_audit(completed) -> None:  # noqa: ANN001
        audit(QueryAudit())

    with report.context({"tenant_id": "acme"}):
        report(QueryEveryInvoice())
        audit(QueryAudit())

    assert audited == [1, 1]


@dataclass
class ErrorLog(TenantOwnedMixin, Entity):
    text: str = ""


class CommandFail(DataTransferObject):
    pass


class ResponseHandled(DataTransferObject):
    value: str


def test_the_error_handler_runs_outside_the_isolation_of_what_failed(tenancy, store):
    bus = billing(tenancy, store, WhenUndeclared.ISOLATE)

    @bus.feature(CommandFail)
    class Fail(Feature):
        def execute(self, dto: CommandFail) -> None:
            raise ValueError("an upstream timed out")

    def record(error: Exception) -> ResponseHandled:
        store.save(ErrorLog(text=str(error)))
        return ResponseHandled(value="handled")

    bus.add_feature_error_handler(record)
    with bus.context({}):
        assert bus(CommandFail(), ResponseHandled).value == "handled"


class QueryLater(DataTransferObject):
    pass


def test_a_thread_handed_the_context_stays_isolated_after_the_use_case_answered(
    tenancy, store
):
    bus = billing(tenancy, store)
    go, counted = threading.Event(), []

    @bus.feature(QueryLater)
    @tenancy.isolated
    class Later(Feature):
        def execute(self, dto: QueryLater) -> None:
            def count_later() -> None:
                go.wait(5)
                counted.append(self.store.count(Invoice, Criteria()).value)

            self.later = ContextThread(target=count_later)
            self.later.start()

    with bus.context({"tenant_id": "acme"}):
        bus(QueryLater())
    go.set()
    for one in threading.enumerate():
        if isinstance(one, ContextThread):
            one.join(5)
    assert counted == [1]


class QueryInBlockWrites(DataTransferObject):
    pass


def test_a_write_as_a_mapping_inside_a_block_by_hand_reaches_the_call(tenancy, store):
    bus = billing(tenancy, store, WhenUndeclared.IGNORE)

    @bus.feature(QueryInBlockWrites)
    class InBlockWrites(Feature):
        def execute(self, dto: QueryInBlockWrites) -> None:
            with self.tenancy.isolated():
                use_context()["seen"] = self.store.count(Invoice, Criteria()).value

    with bus.context({"tenant_id": "acme"}):
        bus(QueryInBlockWrites())
        assert use_context().get("seen") == 1


# --- adding an entity -------------------------------------------------------------------------
def test_an_entity_with_a_tenant_field_nobody_declared_is_told_once_and_shared_silences_it(
    store,
):
    store.add(Note(tenant_id="globex", text="x"))
    tenancy = Tenancy()
    with capture_logs() as logs:
        for _ in range(2):
            with tenancy.with_tenant("acme"), tenancy.isolated():
                assert store.count(Note, Criteria()).value == 1

    (warning,) = told(logs, UNDECLARED_FIELD)
    assert (warning["aggregate"], warning["field"]) == ("Note", "tenant_id")

    meant = Tenancy()
    meant.shared(Note)
    with capture_logs() as logs:
        with meant.with_tenant("acme"), meant.isolated():
            store.count(Note, Criteria())
    assert told(logs, UNDECLARED_FIELD) == []


# --- a record that names another tenant -------------------------------------------------------
def test_a_record_that_names_another_tenant_is_refused_for_what_it_names(tenancy, store):
    with tenancy.with_tenant("acme"), tenancy.isolated():
        with pytest.raises(TenantNotAllowed, match="written to the tenant 'globex'"):
            store.save(Invoice(tenant_id="globex"))


def test_the_refusal_is_the_same_whether_or_not_another_tenant_holds_the_id(tenancy, store):
    """Nothing stored is told: a record naming globex is refused alike for an id globex holds
    and for one nobody holds."""
    theirs = next(one for one in store.fetch_all(Invoice).items if one.tenant_id == "globex")
    with tenancy.with_tenant("acme"), tenancy.isolated():
        for probe in (Invoice(id=theirs.id, tenant_id="globex"), Invoice(tenant_id="globex")):
            with pytest.raises(TenantNotAllowed):
                store.save(probe)
        assert store.get(Invoice, theirs.id) is None


def test_another_tenant_s_record_is_never_found_by_id(tenancy, store):
    theirs = next(one for one in store.fetch_all(Invoice).items if one.tenant_id == "globex")
    with tenancy.with_tenant("acme"), tenancy.isolated():
        assert store.get(Invoice, theirs.id) is None
        with pytest.raises(AggregateNotFound):
            store.save(Invoice(id=theirs.id))


# --- setting a tenant up, taking it down ------------------------------------------------------
LIFECYCLE = InMemoryTenantCatalog(
    Tenant("acme"),
    Tenant("newco", status=TenantStatus.PROVISIONING, placement={"url": "sqlite://newco"}),
    Tenant("oldco", status=TenantStatus.OFFBOARDED, placement={"url": "sqlite://oldco"}),
)


def test_the_code_works_in_a_tenant_being_set_up_or_taken_down_by_naming_its_status():
    tenancy = Tenancy(catalog=LIFECYCLE)
    databases = tenancy.per_tenant(lambda tenant: f"database at {tenant.placement['url']}")

    with tenancy.with_tenant("newco", status=TenantStatus.PROVISIONING):
        assert databases.current == "database at sqlite://newco"
        entered = tenancy.tenant()
        assert entered is not None and entered.status is TenantStatus.PROVISIONING
    with tenancy.with_tenant("oldco", status=TenantStatus.OFFBOARDED):
        assert databases.current == "database at sqlite://oldco"
    with pytest.raises(TenantNotAllowed, match="provisioning"):
        with tenancy.with_tenant("newco"):
            pass


def test_a_caller_never_names_a_tenant_that_is_not_served():
    tenancy = Tenancy(catalog=LIFECYCLE)
    bus = BoundedContext("explicit-lifecycle", log_after_execution=False)
    tenancy.on(bus)

    @bus.feature(QueryCurrencies)
    class Where(Feature):
        def execute(self, dto: QueryCurrencies) -> ResponseCount:
            return ResponseCount(value=len(self.tenancy.selected))

    with bus.context({"user_id": "ana", "tenant_id": "newco"}, kind=CALLER):
        with pytest.raises(TenantNotAllowed, match="provisioning"):
            bus(QueryCurrencies())


class CommandProvision(DataTransferObject):
    pass


def test_once_per_tenant_in_a_status_a_cron_sets_up_every_new_tenant():
    tenancy = Tenancy(catalog=LIFECYCLE)
    bus = BoundedContext("explicit-provisioning", log_after_execution=False)
    tenancy.on(bus)
    provisioned: list[str | None] = []

    @bus.app_service(CommandProvision)
    @tenancy.each_tenant(status=TenantStatus.PROVISIONING)
    class Provision(ApplicationService):
        def execute(self, dto: CommandProvision) -> None:
            provisioned.append(self.tenancy.active)

    with bus.context({}, kind=EntrypointKind.CRON):
        bus(CommandProvision())

    assert provisioned == ["newco"]
    assert tenancy.each(lambda: tenancy.active, status=TenantStatus.OFFBOARDED) == {
        "oldco": "oldco"
    }


# --- a caller's tenant with nothing to validate it --------------------------------------------
def test_a_caller_s_tenant_taken_with_no_memberships_is_told_once(store):
    unvalidated = Tenancy()
    bus = billing(unvalidated, store, WhenUndeclared.IGNORE)
    with capture_logs() as logs:
        for _ in range(2):
            with bus.context({"user_id": "ana", "tenant_id": "globex"}, kind=CALLER):
                bus(QueryCurrencies())
    (warning,) = told(
        logs, "a tenant named by the caller is taken as it came: nothing validates it"
    )
    assert warning["tenant"] == "globex"

    validated = Tenancy(memberships=InMemoryMemberships({"ana": ["acme"]}))
    bus = billing(validated, store, WhenUndeclared.IGNORE)
    with capture_logs() as logs:
        with bus.context({"user_id": "ana", "tenant_id": "acme"}, kind=CALLER):
            bus(QueryCurrencies())
    assert (
        told(logs, "a tenant named by the caller is taken as it came: nothing validates it")
        == []
    )
