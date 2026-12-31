"""`TenantIsolationContract`, proved on a bus of each kind:

- a bus isolated as declared passes every test of it — its own listing, the framework's
  `Search`, `Export`, `Get` and `GetMany`; a read declared across tenants is left out, as it
  declared;
- a read left out of the isolation is named with what it answered of the other tenant — by a
  listing, and by a read naming the other's record;
- a read by identity that refuses another tenant's record otherwise than one nobody holds is
  named: "not yours" tells the caller it exists;
- a contract no read proves anything with says so rather than passing, and a bus with no
  `Tenancy` is named.
"""

from dataclasses import dataclass

import pytest

from sincpro_framework import BoundedContext, DataTransferObject, Feature, ReadOnly
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    EntityReads,
    Export,
    Get,
    GetMany,
    ResponsePaginatedQuery,
    ResponseRecord,
    ResponseRecords,
    Search,
    Streamed,
)
from sincpro_framework.ddd.entity import Entity
from sincpro_framework.ddd.exceptions import AggregateNotFound
from sincpro_framework.plugins.tenancy import (
    Tenancy,
    TenantNotAllowed,
    TenantOwnedMixin,
    WhenUndeclared,
)
from sincpro_framework.test_environment.unit import TenantIsolationContract


@dataclass
class Invoice(TenantOwnedMixin, Entity):
    number: str = ""


class ResponseInvoice(ResponseRecord):
    invoice: Invoice


class ResponseInvoices(ResponseRecords):
    invoices: list[Invoice]


class ResponseListInvoices(ResponsePaginatedQuery):
    invoices: list[Invoice]


class QueryGetInvoice(Get[Invoice, ResponseInvoice]):
    pass


class QueryGetManyInvoices(GetMany[Invoice, ResponseInvoices]):
    pass


class QueryListInvoices(Search[Invoice, ResponseListInvoices]):
    pass


class QueryExportInvoices(Export[Invoice, Streamed]):
    pass


class CommandIssueInvoice(DataTransferObject):
    number: str


class ResponseIssued(DataTransferObject):
    id: str
    number: str


class QueryNumbers(ReadOnly):
    pass


class QueryConsolidated(ReadOnly):
    pass


class ResponseNumbers(DataTransferObject):
    numbers: list[str]


class QueryInvoiceOf(ReadOnly):
    id: str


def billing(
    name: str, when_undeclared: WhenUndeclared = WhenUndeclared.ISOLATE
) -> BoundedContext:
    tenancy = Tenancy()
    bus = BoundedContext(name, log_after_execution=False)
    bus.add_dependency("repository", MemoryRepository())
    tenancy.on(bus, when_undeclared=when_undeclared)

    @bus.feature(
        [QueryGetInvoice, QueryGetManyInvoices, QueryListInvoices, QueryExportInvoices]
    )
    class InvoiceReads(EntityReads[Invoice]):
        pass

    @bus.feature(CommandIssueInvoice)
    class IssueInvoice(Feature):
        def execute(self, dto: CommandIssueInvoice) -> ResponseIssued:
            invoice = Invoice(number=dto.number)
            self.repository.save(invoice)
            return ResponseIssued(id=invoice.id, number=invoice.number)

    @bus.feature(QueryNumbers)
    class Numbers(Feature):
        def execute(self, dto: QueryNumbers) -> ResponseNumbers:
            found = self.repository.search(Invoice)
            return ResponseNumbers(numbers=[one.number for one in found.items])

    @bus.feature(QueryConsolidated)
    @tenancy.without_tenant(reason="a consolidated report")
    class Consolidated(Feature):
        def execute(self, dto: QueryConsolidated) -> ResponseNumbers:
            found = self.repository.search(Invoice)
            return ResponseNumbers(numbers=[one.number for one in found.items])

    return bus


def telling_it_exists(name: str) -> BoundedContext:
    """Billing with a read by identity that tells a caller another tenant holds the record."""
    bus = billing(name)

    @bus.feature(QueryInvoiceOf)
    class InvoiceOf(Feature):
        def execute(self, dto: QueryInvoiceOf) -> ResponseIssued:
            found = self.repository.get(Invoice, dto.id)
            if found is not None:
                return ResponseIssued(id=found.id, number=found.number)
            with self.tenancy.without_tenant(reason="say why it is not found"):
                if self.repository.get(Invoice, dto.id) is not None:
                    raise TenantNotAllowed(f"{dto.id} is another tenant's")
            raise AggregateNotFound(dto.id)

    return bus


def issued(bus: BoundedContext, tenant: str) -> list[str]:
    answer = bus(CommandIssueInvoice(number=f"F-{tenant}-1"), ResponseIssued)
    assert answer is not None
    return [answer.id, answer.number]


class TestAnIsolatedBus(TenantIsolationContract):
    def make_bounded_context(self):
        return billing("isolation-contract-isolated")

    def seed(self, bounded_context, tenant):
        return issued(bounded_context, tenant)


class LeftAlone(TenantIsolationContract):
    """A bus that leaves alone what declares nothing: its reads read every tenant."""

    def make_bounded_context(self):
        return billing("isolation-contract-left-alone", WhenUndeclared.IGNORE)

    def seed(self, bounded_context, tenant):
        return issued(bounded_context, tenant)


class ExportLeftAlone(LeftAlone):
    """Only the export runs: its rows, not its media type, are what it answered."""

    def reads(self, bounded_context):
        return [
            one
            for one in super().reads(bounded_context)
            if isinstance(one, QueryExportInvoices)
        ]


class ProvesNothing(TenantIsolationContract):
    """A seed that names records no read answers."""

    def make_bounded_context(self):
        return billing("isolation-contract-proves-nothing")

    def seed(self, bounded_context, tenant):
        return [f"never-saved-{tenant}"]


class TellsItExists(TenantIsolationContract):
    def make_bounded_context(self):
        return telling_it_exists("isolation-contract-tells-it-exists")

    def seed(self, bounded_context, tenant):
        return issued(bounded_context, tenant)

    def reads_of(self, bounded_context, record):
        return super().reads_of(bounded_context, record) + [QueryInvoiceOf(id=record)]


class NoTenancy(TenantIsolationContract):
    def make_bounded_context(self):
        return BoundedContext("isolation-contract-no-tenancy", log_after_execution=False)


def test_the_reads_run_are_every_read_but_the_one_declared_across_tenants():
    contract = TestAnIsolatedBus()
    bus = contract.make_bounded_context()

    assert sorted(type(one).__name__ for one in contract.reads(bus)) == [
        "QueryExportInvoices",
        "QueryListInvoices",
        "QueryNumbers",
    ]
    assert sorted(type(one).__name__ for one in contract.reads_of(bus, "F-1")) == [
        "QueryGetInvoice",
        "QueryGetManyInvoices",
    ]


def test_a_read_left_out_of_the_isolation_is_named_with_what_it_answered():
    with pytest.raises(
        AssertionError, match=r"answered 'acme' what 'globex' holds: \[.*F-globex-1"
    ):
        LeftAlone().test_no_read_answers_a_tenant_what_another_holds()


def test_an_export_left_out_of_the_isolation_is_named_by_the_rows_it_streamed():
    with pytest.raises(
        AssertionError, match=r"QueryExportInvoices answered 'acme' what 'globex' holds"
    ):
        ExportLeftAlone().test_no_read_answers_a_tenant_what_another_holds()


def test_a_read_naming_another_tenant_s_record_that_finds_it_is_named():
    with pytest.raises(AssertionError, match=r"answered 'acme' the record '\w+' of 'globex'"):
        LeftAlone().test_a_read_naming_another_tenant_s_record_finds_nothing()


def test_a_read_that_refuses_another_tenant_s_record_as_not_yours_is_named():
    with pytest.raises(
        AssertionError,
        match=r"QueryInvoiceOf answered 'acme' .* refused: TenantNotAllowed .* refused: AggregateNotFound",
    ):
        TellsItExists().test_a_read_naming_another_tenant_s_record_finds_nothing()


def test_a_contract_no_read_proves_anything_with_says_so():
    with pytest.raises(AssertionError, match="no read answered a tenant its own records"):
        ProvesNothing().test_no_read_answers_a_tenant_what_another_holds()


def test_a_bus_with_no_tenancy_is_named():
    with pytest.raises(AssertionError, match="has no Tenancy"):
        NoTenancy().test_the_tenancy_of_the_bus_is_wired_as_declared()
