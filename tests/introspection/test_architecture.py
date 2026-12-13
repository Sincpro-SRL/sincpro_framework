"""The architecture map of a composition — what each bounded context is made of and how the contexts
meet — read off the registries and the handlers' own source, the same bytes every time.

Billing issues invoices and records `InvoiceIssued`; Payments handles it and answers how much an
invoice was paid. Billing calls Payments' bus and reads its `Payment` model directly; Payments
calls Billing back: a cycle. A note on an invoice is an interaction that saves by itself.
"""

import json
import sys
from dataclasses import dataclass

import pytest

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.auth import AccessControl, Permission, security
from sincpro_framework.context import InMemoryContexts
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    ActiveRecordMixin,
    Condition,
    DeliverableEventMixin,
    DomainEvent,
    Entity,
    Operator,
)
from sincpro_framework.ddd.repositories.hooks import Hook, Hooks
from sincpro_framework.entrypoints.__main__ import main
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.interactions import Interaction, InteractionCommand
from sincpro_framework.introspection import (
    architecture_of,
    effective_patterns,
    export_architecture,
)


class BillingPermission(Permission):
    ISSUE = "billing.invoice.issue"
    SUPERVISE = "billing.invoice.supervise"


@dataclass(kw_only=True)
class InvoiceIssued(DeliverableEventMixin, DomainEvent):
    name = "tests.architecture.invoice.v1.issued"


@dataclass(kw_only=True)
class InvoiceNoted(DomainEvent):
    name = "tests.architecture.invoice.v1.noted"


class BillingModel(ActiveRecordMixin):
    pass


class PaymentsModel(ActiveRecordMixin):
    pass


@dataclass
class Invoice(BillingModel, Entity):
    customer: str = ""
    total: int = 0

    def issue(self) -> None:
        self.record(InvoiceIssued())

    def note(self) -> None:
        self.record(InvoiceNoted())


@dataclass
class Payment(PaymentsModel, Entity):
    invoice_id: str = ""
    amount: int = 0


class CommandIssueInvoice(DataTransferObject):
    customer: str
    total: int


class ResponseIssueInvoice(DataTransferObject):
    id: str


class QueryUnpaidInvoices(DataTransferObject):
    customer: str


class ResponseUnpaidInvoices(DataTransferObject):
    ids: list[str]


class QueryPaidAmount(DataTransferObject):
    invoice_id: str


class ResponsePaidAmount(DataTransferObject):
    amount: int


class CommandRemindCustomer(DataTransferObject):
    invoice_id: str


class NoteState(DataTransferObject):
    text: str = ""


class WriteNote(InteractionCommand):
    text: str


class Broker:
    def publish(self, event: DomainEvent) -> None:
        pass


def composed(
    monkeypatch: pytest.MonkeyPatch, publish: bool = False
) -> tuple[UseFramework, UseFramework]:
    """Billing and Payments, each with its repository, its models bound to it, and each other's
    bus."""
    monkeypatch.setattr(BillingModel, "_bound_repository", None, raising=False)
    monkeypatch.setattr(PaymentsModel, "_bound_repository", None, raising=False)
    hooks = Hooks(None)

    @hooks.on(Invoice)
    class StampsTotal(Hook):
        def before_save(self, invoice: Invoice) -> None:
            invoice.total = max(invoice.total, 0)

    billing = UseFramework("billing", log_after_execution=False)
    payments = UseFramework("payments", log_after_execution=False)
    billing.store_context_in(InMemoryContexts())
    billing_repository = MemoryRepository(
        hooks=hooks, publish_on_commit=Broker() if publish else None
    )
    payments_repository = MemoryRepository()
    billing.add_dependency("repository", billing_repository)
    billing.add_dependency("payments", payments)
    billing.configure_active_record_model(BillingModel, billing_repository)
    payments.add_dependency("repository", payments_repository)
    payments.add_dependency("billing", billing)
    payments.configure_active_record_model(PaymentsModel, payments_repository)
    auth = AccessControl[BillingPermission]()
    auth.on(billing)

    @billing.feature(CommandIssueInvoice)
    @auth.requires(BillingPermission.ISSUE)
    class IssueInvoice(Feature):
        def execute(self, dto: CommandIssueInvoice) -> ResponseIssueInvoice:
            invoice = Invoice(customer=dto.customer, total=dto.total)
            invoice.issue()
            with self.repository.context() as repository:
                repository.save(invoice)
            self.payments(QueryPaidAmount(invoice_id=invoice.id), ResponsePaidAmount)
            return ResponseIssueInvoice(id=invoice.id)

    @billing.feature(QueryUnpaidInvoices)
    class UnpaidInvoices(Feature):
        def execute(self, dto: QueryUnpaidInvoices) -> ResponseUnpaidInvoices:
            paid = {one.invoice_id for one in Payment.fetch_all()}
            mine = Invoice.fetch_all()
            return ResponseUnpaidInvoices(ids=[one.id for one in mine if one.id not in paid])

    @billing.feature(CommandRemindCustomer)
    @auth.authenticated
    class RemindCustomer(Feature):
        def execute(self, dto: CommandRemindCustomer) -> None:
            return None

    @billing.interaction
    class NoteOnInvoice(Interaction[NoteState]):
        @billing.interaction.operation
        def write(self, dto: WriteNote) -> None:
            self.state.text = dto.text
            self.repository.save(Invoice(customer=dto.text))

    @payments.feature(QueryPaidAmount)
    class PaidAmount(Feature):
        def execute(self, dto: QueryPaidAmount) -> ResponsePaidAmount:
            with security.as_system("payments: the amounts of any customer"):
                found = Payment.fetch_all()
            return ResponsePaidAmount(
                amount=sum(one.amount for one in found if one.invoice_id == dto.invoice_id)
            )

    @payments.feature(InvoiceIssued)
    class OpenReceivable(Feature):
        def execute(self, dto: InvoiceIssued) -> None:
            self.billing(CommandRemindCustomer(invoice_id=dto.entity_id or ""))

    auth.record_rule(
        Invoice,
        lambda me: Condition(field="customer", value=me.subject),
        granted_by=BillingPermission.ISSUE,
        name="own invoices",
    )
    auth.record_rule(Invoice, granted_by=BillingPermission.SUPERVISE, name="every invoice")
    auth.record_rule(
        Invoice,
        Condition(field="total", value=0, operator=Operator.GT),
        within=(UnpaidInvoices,),
        name="what is owed, to list unpaid",
    )
    auth.field_rule(Invoice, read=lambda i: {i.total: BillingPermission.SUPERVISE})
    return billing, payments


def test_each_use_case_says_its_kind_its_access_what_it_uses_and_how_it_reads(monkeypatch):
    billing, payments = composed(monkeypatch)

    use_cases = architecture_of([billing, payments])["contexts"]["billing"]["use_cases"]

    issue = use_cases["billing.CommandIssueInvoice"]
    assert issue["kind"] == "feature"
    assert issue["role"] == "command"
    assert (issue["access"], issue["access_kind"]) == ("billing.invoice.issue", "requires")
    assert issue["uses"] == ["payments", "repository"]
    assert issue["reads"] == []  # it opens a unit of work and saves: no read
    unpaid = use_cases["billing.QueryUnpaidInvoices"]
    assert unpaid["reads"] == ["active_record"]
    assert unpaid["models"] == ["billing.Invoice", "payments.Payment"]
    assert unpaid["access"] == "open"
    assert use_cases["billing.CommandRemindCustomer"]["access_kind"] == "authenticated"
    write = use_cases["billing.WriteNote"]
    assert (write["kind"], write["interaction"]) == ("interaction", "NoteOnInvoice")
    assert write["delegates_to_feature"] is False
    assert write["writes"] == 1


def test_an_unguarded_context_says_no_access_and_an_event_handler_what_it_reacts_to(
    monkeypatch,
):
    billing, payments = composed(monkeypatch)

    payments_map = architecture_of([billing, payments])["contexts"]["payments"]

    assert payments_map["guarded"] is False
    paid = payments_map["use_cases"]["payments.QueryPaidAmount"]
    assert "access" not in paid
    assert paid["as_system"] == 1
    reacting = payments_map["use_cases"]["tests.architecture.invoice.v1.issued"]
    assert reacting["kind"] == "event_handler"
    assert reacting["reacts_to"] == "tests.architecture.invoice.v1.issued"
    assert reacting["uses"] == ["billing"]


def test_an_aggregate_says_its_binding_hooks_rules_and_the_events_it_records(monkeypatch):
    billing, payments = composed(monkeypatch)

    invoice = architecture_of([billing, payments])["contexts"]["billing"]["entities"][
        "Invoice"
    ]

    assert invoice["active_record"] is True
    assert invoice["hooks"] == ["StampsTotal"]
    assert invoice["records"] == [
        "tests.architecture.invoice.v1.issued",
        "tests.architecture.invoice.v1.noted",
    ]
    assert invoice["record_rules"] == [
        {"name": "own invoices", "granted_by": "billing.invoice.issue", "within": []},
        {"name": "every invoice", "granted_by": "billing.invoice.supervise", "within": []},
        {
            "name": "what is owed, to list unpaid",
            "granted_by": None,
            "within": ["billing.QueryUnpaidInvoices"],
        },
    ]
    assert invoice["field_rules"] == {
        "total": {"read": ["billing.invoice.supervise"], "change": []}
    }


def test_an_event_says_whether_it_is_deliverable_who_records_it_and_who_handles_it(
    monkeypatch,
):
    billing, payments = composed(monkeypatch)

    events = architecture_of([billing, payments])["contexts"]["billing"]["events"]

    assert events["tests.architecture.invoice.v1.issued"] == {
        "class": f"{__name__}.InvoiceIssued",
        "deliverable": True,
        "recorded_by": ["Invoice"],
        "handled_by": ["payments.composed.<locals>.OpenReceivable"],
    }
    assert events["tests.architecture.invoice.v1.noted"]["deliverable"] is False
    assert events["tests.architecture.invoice.v1.noted"]["handled_by"] == []


def test_a_repository_dependency_says_what_it_offers_and_a_bus_the_context_it_is(monkeypatch):
    billing, payments = composed(monkeypatch, publish=True)

    dependencies = architecture_of([billing, payments])["contexts"]["billing"]["dependencies"]

    repository = dependencies["repository"]
    assert repository["kind"] == "repository"
    assert repository["transacts"] is True
    assert repository["publishes_on_commit"] is True
    assert repository["hooks"] == ["StampsTotal"]
    assert dependencies["payments"] == {"kind": "bounded_context", "context": "payments"}


def test_the_contexts_meet_by_bus_by_active_record_and_by_event(monkeypatch):
    billing, payments = composed(monkeypatch)

    integrations = architecture_of([billing, payments])["integrations"]

    assert integrations == [
        {
            "from": "billing",
            "to": "payments",
            "by": "active_record",
            "use_cases": ["billing.QueryUnpaidInvoices"],
        },
        {
            "from": "billing",
            "to": "payments",
            "by": "bus",
            "use_cases": ["billing.CommandIssueInvoice"],
        },
        {
            "from": "billing",
            "to": "payments",
            "by": "event",
            "use_cases": ["payments.composed.<locals>.OpenReceivable"],
        },
        {
            "from": "payments",
            "to": "billing",
            "by": "bus",
            "use_cases": ["tests.architecture.invoice.v1.issued"],
        },
    ]


def test_the_problems_name_what_only_the_whole_map_shows(monkeypatch):
    billing, payments = composed(monkeypatch)

    problems = architecture_of([billing, payments])["problems"]

    assert (
        "the contexts billing → payments → billing call each other in a cycle: contexts form "
        "a layered graph, and a cycle means neither can change or move alone"
    ) in problems
    assert (
        "tests.architecture.invoice.v1.issued is deliverable but no repository of billing "
        "publishes on commit: nobody hands it on"
    ) in problems
    assert (
        "billing.NoteOnInvoice writes inside its operations: the business write belongs in a "
        "Feature it calls through self.feature_bus"
    ) in problems
    assert (
        "billing.QueryUnpaidInvoices reads payments's Payment through Active Record: another "
        "context's records, outside its bus"
    ) in problems


def test_publishing_on_commit_answers_the_deliverable_event(monkeypatch):
    billing, payments = composed(monkeypatch, publish=True)

    problems = architecture_of([billing, payments])["problems"]

    assert not [one for one in problems if "nobody hands it on" in one]


def test_the_patterns_count_the_mechanisms_each_question_is_answered_with(monkeypatch):
    billing, payments = composed(monkeypatch)

    patterns = architecture_of([billing, payments])["patterns"]

    assert patterns["use_case_kinds"] == {
        "mechanisms": {"event_handler": 1, "feature": 4, "interaction": 1},
        "effective": effective_patterns({"event_handler": 1, "feature": 4, "interaction": 1}),
    }
    assert patterns["reads"] == {"mechanisms": {"active_record": 2}, "effective": 1.0}
    assert patterns["reaching_past_the_caller"]["mechanisms"] == {"as_system": 1, "within": 1}
    assert patterns["data_rules"]["mechanisms"] == {"field_rule": 1, "grant": 2, "within": 1}
    assert patterns["interaction_writes"]["mechanisms"] == {"operation": 1}
    assert patterns["integrations"]["mechanisms"] == {
        "active_record": 1,
        "bus": 2,
        "event": 1,
    }


@pytest.mark.parametrize(
    "mechanisms, effective",
    [
        ({"repository": 10}, 1.0),
        ({"repository": 5, "active_record": 5}, 2.0),
        ({"repository": 9, "active_record": 1}, 1.38),
        ({"a": 1, "b": 1, "c": 1}, 3.0),
        ({}, 0.0),
    ],
)
def test_effective_patterns_is_how_many_mechanisms_the_code_really_leans_on(
    mechanisms, effective
):
    assert effective_patterns(mechanisms) == effective


def test_the_same_composition_maps_to_the_same_bytes(monkeypatch, tmp_path):
    billing, payments = composed(monkeypatch)

    first = architecture_of([billing, payments])
    written = export_architecture([payments, billing], tmp_path / "architecture.json")

    assert architecture_of([payments, billing]) == first
    assert written == first["version"]
    assert (tmp_path / "architecture.json").read_text(encoding="utf-8") == (
        json.dumps(first, indent=2, sort_keys=True, ensure_ascii=False, default=str) + "\n"
    )


def test_two_buses_with_one_name_are_refused(monkeypatch):
    billing, _ = composed(monkeypatch)

    with pytest.raises(ProgrammingError, match="two buses are named billing"):
        architecture_of([billing, UseFramework("billing", log_after_execution=False)])


def test_the_command_line_prints_the_map_of_the_buses_it_is_named(monkeypatch, capsys):
    billing, payments = composed(monkeypatch)
    monkeypatch.setattr(sys.modules[__name__], "COMPOSED", [billing, payments], raising=False)

    assert main(["architecture", f"{__name__}:COMPOSED"]) == 0

    assert json.loads(capsys.readouterr().out) == architecture_of([billing, payments])
