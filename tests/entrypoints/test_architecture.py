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
from sincpro_framework.entrypoints import (
    architecture_of,
    architecture_review,
    effective_patterns,
    export_architecture,
)
from sincpro_framework.entrypoints.__main__ import main
from sincpro_framework.entrypoints.services.architecture import _cycles
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.interactions import Interaction, InteractionCommand
from sincpro_framework.introspection import entity_tags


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

    @hooks.on(Invoice)
    class AuditsInvoice(Hook):
        def after_save(self, invoice: Invoice) -> None:
            pass

    hooks = hooks.without(AuditsInvoice)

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
    @entity_tags(Invoice)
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
    assert unpaid["models"] == [
        {"context": "billing", "entity": "Invoice"},
        {"context": "payments", "entity": "Payment"},
    ]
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
        "handled_by": [
            {"context": "payments", "handler": "composed.<locals>.OpenReceivable"}
        ],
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
            "use_cases": ["composed.<locals>.OpenReceivable"],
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
        "the contexts billing and payments call one another in a cycle: contexts form a "
        "layered graph, and in a cycle none of them can change or move alone"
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


def test_the_complexity_is_how_far_each_part_strays_from_one_pattern_per_question(
    monkeypatch,
):
    """dispersion = Σ (effective − 1): the whole, each context, and the widest question."""
    billing, payments = composed(monkeypatch)

    architecture = architecture_of([billing, payments])
    complexity = architecture["complexity"]

    effective = {
        question: one["effective"]
        for question, one in architecture["patterns"].items()
        if one["effective"]
    }
    assert complexity["effective"] == effective
    assert complexity["dispersion"] == round(
        sum(value - 1 for value in effective.values()), 2
    )
    assert complexity["widest"] == max(sorted(effective), key=effective.__getitem__)
    assert complexity["problems"] == len(architecture["problems"])
    assert sorted(complexity["by_context"]) == ["billing", "payments"]
    assert complexity["by_context"]["payments"]["effective"]["use_case_kinds"] == 2.0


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


def test_the_map_builds_no_bus_and_leaves_the_hooks_open(monkeypatch):
    """Reading builds no bus — a build joins the process store — and closes no hook collection:
    a hook registered afterwards is not late, and the map stays the same."""
    billing, payments = composed(monkeypatch)
    hooks = billing.dynamic_dep_registry["repository"].hooks

    first = architecture_of([billing, payments])

    assert not billing.is_ready and not payments.is_ready

    @hooks.on(Payment)
    class Registered(Hook):
        def before_save(self, payment: Payment) -> None:
            payment.amount = max(payment.amount, 0)

    assert architecture_of([billing, payments])["contexts"]["billing"]["dependencies"][
        "repository"
    ]["hooks"] == ["Registered", "StampsTotal"]
    assert first["contexts"]["billing"]["dependencies"]["repository"]["hooks"] == [
        "StampsTotal"
    ]


LOOKUP: dict[str, str] = {}


def test_a_lookup_named_like_a_read_is_no_model(monkeypatch):
    """`LOOKUP.get(...)` reads a dictionary, not an Active Record model."""
    billing, payments = composed(monkeypatch)

    class QueryLabel(DataTransferObject):
        key: str

    @billing.feature(QueryLabel)
    class Label(Feature):
        def execute(self, dto: QueryLabel) -> None:
            LOOKUP.get(dto.key)

    label = architecture_of([billing, payments])["contexts"]["billing"]["use_cases"][
        f"billing.{QueryLabel.__name__}"
    ]
    assert (label["reads"], label["models"]) == ([], [])


def test_an_event_is_handled_by_its_wire_name_whatever_class_the_handler_declares(
    monkeypatch,
):
    """Payments may declare its own class for Billing's event: dispatch matches the name."""
    billing, payments = composed(monkeypatch)

    @dataclass(kw_only=True)
    class IssuedAsPaymentsReadsIt(DomainEvent):
        name = "tests.architecture.invoice.v1.issued"

    audit = UseFramework("audit", log_after_execution=False)

    @audit.feature(IssuedAsPaymentsReadsIt)
    class Audits(Feature):
        def execute(self, dto: IssuedAsPaymentsReadsIt) -> None:
            return None

    events = architecture_of([billing, payments, audit])["contexts"]["billing"]["events"]
    assert [
        one["context"] for one in events["tests.architecture.invoice.v1.issued"]["handled_by"]
    ] == ["audit", "payments"]


def test_a_context_named_with_a_dot_keeps_its_name(monkeypatch):
    """A model read by its own context, `sales.eu`, is no integration with a `sales` context."""
    monkeypatch.setattr(BillingModel, "_bound_repository", None, raising=False)
    sales = UseFramework("sales.eu", log_after_execution=False)
    repository = MemoryRepository()
    sales.add_dependency("repository", repository)
    sales.configure_active_record_model(BillingModel, repository)

    @sales.feature(QueryUnpaidInvoices)
    class Unpaid(Feature):
        def execute(self, dto: QueryUnpaidInvoices) -> ResponseUnpaidInvoices:
            return ResponseUnpaidInvoices(ids=Invoice.fetch_all().ids)

    architecture = architecture_of(sales)

    assert architecture["integrations"] == []
    assert not [one for one in architecture["problems"] if "Active Record" in one]


def test_a_layered_composition_has_no_cycle_and_a_ring_is_one(monkeypatch):
    """Thirty contexts, each calling every later one — a billion paths to walk one by one —:
    no cycle, found in one pass. Three in a ring: one cycle naming the three."""
    layers = [f"layer{index:02d}" for index in range(30)]
    dense = [
        (one, later) for index, one in enumerate(layers) for later in layers[index + 1 :]
    ]
    assert _cycles(dense) == []
    assert _cycles([*dense, ("layer29", "layer00")]) == [sorted(layers)]

    ring = [UseFramework(name, log_after_execution=False) for name in ("a", "b", "c")]

    class CommandPing(DataTransferObject):
        pass

    for bus, following in zip(ring, [*ring[1:], ring[0]]):
        bus.add_dependency("next_context", following)

        @bus.feature(CommandPing)
        class Ping(Feature):
            def execute(self, dto: CommandPing) -> None:
                self.next_context(CommandPing())

    assert (
        "the contexts a, b and c call one another in a cycle: contexts form a layered graph, "
        "and in a cycle none of them can change or move alone"
    ) in architecture_of(ring)["problems"]


def test_a_hook_on_a_base_class_is_told_on_each_aggregate_it_covers(monkeypatch):
    """`@hooks.on(object)` runs on every record: told on Invoice, and `object` is no aggregate."""
    billing, payments = composed(monkeypatch)
    hooks = billing.dynamic_dep_registry["repository"].hooks

    @hooks.on(object)
    class Everywhere(Hook):
        def before_save(self, record: object) -> None:
            return None

    entities = architecture_of([billing, payments])["contexts"]["billing"]["entities"]

    assert "object" not in entities
    assert entities["Invoice"]["hooks"] == ["Everywhere", "StampsTotal"]


def test_hooks_on_a_base_and_its_subclass_list_the_subclass_alone_in_either_order():
    """A base class is no aggregate, whichever of the two hooks registered first."""

    class Base(Entity):
        pass

    class Concrete(Base):
        pass

    for order in ((Base, Concrete), (Concrete, Base)):
        bus = UseFramework("ordered", log_after_execution=False)
        hooks = Hooks()
        bus.add_dependency("repository", MemoryRepository(hooks=hooks))
        for target in order:

            @hooks.on(target)
            class Stamps(Hook):
                def before_save(self, record: Entity) -> None:
                    return None

        assert list(architecture_of(bus)["contexts"]["ordered"]["entities"]) == ["Concrete"]


def test_a_broad_hook_is_told_only_on_the_models_its_repository_writes(monkeypatch):
    """`object` hooked on one repository runs on nothing another repository writes."""
    billing, payments = composed(monkeypatch)
    other = MemoryRepository()
    billing.add_dependency("other_repository", other)
    monkeypatch.setattr(BillingModel, "_bound_repository", other, raising=False)
    hooks = billing.dynamic_dep_registry["repository"].hooks

    @hooks.on(object)
    class Everywhere(Hook):
        def before_save(self, record: object) -> None:
            return None

    entities = architecture_of([billing, payments])["contexts"]["billing"]["entities"]

    assert "Everywhere" not in entities["Invoice"]["hooks"]


def test_the_summary_counts_the_map_by_category(monkeypatch):
    """Active Record entities, use cases per kind and per entity, handlers per event, rules and
    the Commands they are within — counted from the map itself."""
    billing, payments = composed(monkeypatch)

    architecture = architecture_of([billing, payments])
    summary = architecture["summary"]

    entities = [
        one
        for context in architecture["contexts"].values()
        for one in context["entities"].values()
    ]
    use_cases = [
        one
        for context in architecture["contexts"].values()
        for one in context["use_cases"].values()
    ]
    assert summary["contexts"] == 2
    assert summary["entities"]["total"] == len(entities)
    assert summary["entities"]["active_record"] == sum(
        one["active_record"] for one in entities
    )
    assert summary["use_cases"]["total"] == len(use_cases)
    assert sum(summary["use_cases"]["by_kind"].values()) == len(use_cases)
    assert summary["use_cases"]["by_entity"]["billing.Invoice"] == {"feature": 1}
    assert summary["events"]["handlers"] == {
        "tests.architecture.invoice.v1.issued": 1,
        "tests.architecture.invoice.v1.noted": 0,
    }
    assert summary["events"]["without_handler"] == ["tests.architecture.invoice.v1.noted"]
    assert summary["data_rules"]["record_rules"] == 3
    assert summary["data_rules"]["field_rules"] == 1
    assert summary["data_rules"]["within_commands"] == [
        f"billing.{QueryUnpaidInvoices.__name__}"
    ]
    assert summary["integrations"] == {"active_record": 1, "bus": 2, "event": 1}


def test_the_review_is_a_prompt_by_category_followed_by_the_map(monkeypatch, capsys):
    billing, payments = composed(monkeypatch)
    monkeypatch.setattr(sys.modules[__name__], "COMPOSED", [billing, payments], raising=False)

    review = architecture_review([billing, payments])
    prompt, _, document = review.partition("Architecture map:\n")

    assert "Bounded contexts and integrations" in prompt and "Complexity" in prompt
    assert json.loads(document) == architecture_of([billing, payments])
    assert main(["architecture", "--review", f"{__name__}:COMPOSED"]) == 0
    assert capsys.readouterr().out == review + "\n"
