"""The architecture map of a composition — what each bounded context is made of and how the contexts
meet — read off the registries and the handlers' own source, the same bytes every time.

Billing issues invoices and records `InvoiceIssued`; Payments handles it and answers how much an
invoice was paid. Billing calls Payments' bus and reads its `Payment` model directly; Payments
calls Billing back: a cycle. A note on an invoice is an interaction that saves by itself.
"""

import inspect
import json
import sys
from dataclasses import dataclass, field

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
    Edit,
    Entity,
    EntityEdits,
    Get,
    Operator,
    Query,
    ResponseEdit,
    ResponsePaginatedQuery,
    ResponseRecord,
)
from sincpro_framework.ddd.entity.entity_collection import EntityCollection
from sincpro_framework.ddd.events import ChangeTrackingMixin
from sincpro_framework.ddd.repositories.hooks import Hook, Hooks
from sincpro_framework.entrypoints import (
    FastApiGateway,
    architecture_of,
    architecture_review,
    effective_patterns,
    export_architecture,
    focused,
)
from sincpro_framework.entrypoints.__main__ import main
from sincpro_framework.entrypoints.entrypoint.decorators import rest
from sincpro_framework.entrypoints.services.architecture import _cycles
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.interactions import Interaction, InteractionCommand
from sincpro_framework.introspection import entity_tags
from sincpro_framework.registry import Registry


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

    @staticmethod
    def filter_overdue() -> Condition:
        """Builds a criteria: it reads nothing."""
        return Condition(field="total", value=0, operator=Operator.GT)


@dataclass
class Payment(PaymentsModel, Entity):
    invoice_id: str = ""
    amount: int = 0

    @classmethod
    def settled(cls) -> int:
        """Reads: a query of the model's own."""
        return len(list(cls.fetch_all()))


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
    declared = [one.pop("declared_at") for one in invoice["record_rules"]]
    assert invoice["record_rules"] == [
        {"name": "own invoices", "granted_by": "billing.invoice.issue", "within": []},
        {"name": "every invoice", "granted_by": "billing.invoice.supervise", "within": []},
        {
            "name": "what is owed, to list unpaid",
            "granted_by": None,
            "within": ["billing.QueryUnpaidInvoices"],
        },
    ]
    # each rule says the line of the project that declared it — the test's own, here
    assert all(at.startswith("tests/entrypoints/test_architecture.py:") for at in declared)
    assert len(set(declared)) == 3
    total = invoice["field_rules"]["total"]
    assert total.pop("declared_at")[0].startswith("tests/entrypoints/test_architecture.py:")
    assert total == {"read": ["billing.invoice.supervise"], "change": []}


def test_an_event_says_whether_it_is_deliverable_who_records_it_and_who_handles_it(
    monkeypatch,
):
    billing, payments = composed(monkeypatch)

    events = architecture_of([billing, payments])["contexts"]["billing"]["events"]

    assert events["tests.architecture.invoice.v1.issued"] == {
        "class": f"{__name__}.InvoiceIssued",
        "deliverable": True,
        "purpose": None,
        "location": f"tests/entrypoints/test_architecture.py:{inspect.getsourcelines(InvoiceIssued)[1]}",
        "recorded_by": ["Invoice"],
        "recorded_in": ["billing.CommandIssueInvoice"],  # through `invoice.issue()`
        "handled_by": [
            {
                "context": "payments",
                "use_case": "tests.architecture.invoice.v1.issued",
                "handler": f"{__name__}.composed.<locals>.OpenReceivable",
            }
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
            "receives": ["payments.QueryPaidAmount"],
        },
        {
            "from": "billing",
            "to": "payments",
            "by": "event",
            "use_cases": ["tests.architecture.invoice.v1.issued"],
        },
        {
            "from": "payments",
            "to": "billing",
            "by": "bus",
            "use_cases": ["tests.architecture.invoice.v1.issued"],
            "receives": ["billing.CommandRemindCustomer"],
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
    written = [one for one in use_cases if not one.get("operation", {}).get("generated")]
    assert summary["use_cases"]["total"] == len(written)
    assert summary["use_cases"]["generated"] == len(use_cases) - len(written)
    assert sum(summary["use_cases"]["by_kind"].values()) == len(written)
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


def test_the_full_review_is_a_prompt_by_category_followed_by_the_map(monkeypatch, capsys):
    billing, payments = composed(monkeypatch)
    monkeypatch.setattr(sys.modules[__name__], "COMPOSED", [billing, payments], raising=False)

    review = architecture_review([billing, payments], full=True)
    prompt, _, document = review.partition("Architecture map:\n")

    assert "Bounded contexts and integrations" in prompt and "Complexity" in prompt
    assert json.loads(document) == architecture_of([billing, payments])
    assert main(["architecture", "--review", "--full", f"{__name__}:COMPOSED"]) == 0
    assert capsys.readouterr().out == review + "\n"


class CommandMarkInvoice(DataTransferObject):
    invoice_id: str


class CommandForget(DataTransferObject):
    key: str


def test_an_event_a_use_case_records_on_a_record_it_holds_is_listed_with_its_write(
    monkeypatch,
):
    """`invoice.record(InvoiceNoted()); invoice.save()` inside a Feature: the event is recorded
    in that use case, and the save is a write of the Invoice model."""
    billing, payments = composed(monkeypatch)

    @billing.feature(CommandMarkInvoice)
    class MarkInvoice(Feature):
        def execute(self, dto: CommandMarkInvoice) -> None:
            invoice = Invoice(customer=dto.invoice_id)
            invoice.record(InvoiceNoted())
            invoice.save()

    context = architecture_of([billing, payments])["contexts"]["billing"]
    mark = context["use_cases"]["billing.CommandMarkInvoice"]

    assert mark["records"] == ["tests.architecture.invoice.v1.noted"]
    assert mark["writes"] == 1
    assert mark["writes_models"] == [{"context": "billing", "entity": "Invoice"}]
    assert context["events"]["tests.architecture.invoice.v1.noted"]["recorded_in"] == [
        "billing.CommandMarkInvoice"
    ]


def test_removing_from_a_list_or_the_state_is_no_write(monkeypatch):
    billing, payments = composed(monkeypatch)

    @billing.feature(CommandForget)
    class Forget(Feature):
        def execute(self, dto: CommandForget) -> None:
            keys = [dto.key]
            keys.remove(dto.key)
            self.seen.remove(dto.key)

    use_cases = architecture_of([billing, payments])["contexts"]["billing"]["use_cases"]

    assert use_cases["billing.CommandForget"]["writes"] == 0
    assert use_cases["billing.WriteNote"]["writes"] == 1  # self.repository.save(...)


def test_an_entity_tagged_by_another_context_is_listed_there_as_a_reference(monkeypatch):
    """Billing tags Payment, bound to Payments: one aggregate, counted once, owned by Payments."""
    billing, payments = composed(monkeypatch)

    @billing.feature(CommandForget)
    @entity_tags(Payment)
    class Forget(Feature):
        def execute(self, dto: CommandForget) -> None:
            return None

    architecture = architecture_of([billing, payments])

    assert architecture["contexts"]["billing"]["entities"]["Payment"] == {
        "foreign": True,
        "context": "payments",
        "use_cases": ["billing.CommandForget"],
    }
    assert "Payment" in architecture["contexts"]["payments"]["entities"]
    entities = sum(
        1
        for context in architecture["contexts"].values()
        for one in context["entities"].values()
        if not one.get("foreign")
    )
    assert architecture["summary"]["entities"]["total"] == entities


def test_a_model_belongs_to_the_bus_that_bound_its_mixin_even_on_a_shared_repository(
    monkeypatch,
):
    monkeypatch.setattr(BillingModel, "_bound_repository", None, raising=False)
    shared = MemoryRepository()
    sales = UseFramework("sales", log_after_execution=False)
    stock = UseFramework("stock", log_after_execution=False)
    sales.add_dependency("repository", shared)
    stock.add_dependency("repository", shared)
    stock.configure_active_record_model(BillingModel, shared)

    @stock.feature(QueryUnpaidInvoices)
    class Unpaid(Feature):
        def execute(self, dto: QueryUnpaidInvoices) -> ResponseUnpaidInvoices:
            return ResponseUnpaidInvoices(ids=Invoice.fetch_all().ids)

    architecture = architecture_of([sales, stock])

    assert architecture["contexts"]["stock"]["use_cases"]["stock.QueryUnpaidInvoices"][
        "models"
    ] == [{"context": "stock", "entity": "Invoice"}]
    assert architecture["integrations"] == []


def test_the_operations_an_interaction_generates_are_marked_and_left_out_of_the_counts(
    monkeypatch,
):
    billing, payments = composed(monkeypatch)

    architecture = architecture_of([billing, payments])
    use_cases = [
        one
        for context in architecture["contexts"].values()
        for one in context["use_cases"].values()
    ]
    generated = [one for one in use_cases if one.get("operation", {}).get("generated")]
    written = [one for one in use_cases if one not in generated and "access_kind" in one]

    assert generated and all(one["kind"] == "interaction" for one in generated)
    assert architecture["contexts"]["billing"]["use_cases"]["billing.WriteNote"][
        "operation"
    ] == {"member": "write", "kind": "write", "generated": False}
    assert sum(architecture["summary"]["access"].values()) == len(written)
    assert architecture["summary"]["use_cases"]["handlers_by_kind"]["interaction"] == 1


def test_a_rule_within_a_handler_names_every_command_it_answers(monkeypatch):
    billing, payments = composed(monkeypatch)
    note = next(handler for dto, handler in billing.handlers().items() if dto is WriteNote)
    AccessControl.of(billing).record_rule(  # type: ignore[union-attr]
        Invoice,
        Condition(field="total", value=0, operator=Operator.GT),
        within=(note,),
        name="noted",
    )

    rules = architecture_of([billing, payments])["contexts"]["billing"]["entities"][
        "Invoice"
    ]["record_rules"]
    within = next(one["within"] for one in rules if one["name"] == "noted")

    assert within == sorted(
        f"billing.{dto.__name__}"
        for dto, handler in billing.handlers().items()
        if handler is note
    )
    assert len(within) > 1


class Audited:
    """A mixin that is no entity."""


class Ticket(Audited, Entity):
    """A ticket nobody tags."""


class Unseen(Entity):
    """An entity only a rule names."""


def test_a_hook_on_a_mixin_lists_the_entities_that_inherit_it_and_a_rule_its_entity(
    monkeypatch,
):
    billing, payments = composed(monkeypatch)
    hooks = billing.dynamic_dep_registry["repository"].hooks

    @hooks.on(Audited)
    class Stamps(Hook):
        def before_save(self, record: Audited) -> None:
            return None

    AccessControl.of(billing).record_rule(  # type: ignore[union-attr]
        Unseen, granted_by=BillingPermission.SUPERVISE, name="all unseen"
    )

    entities = architecture_of([billing, payments])["contexts"]["billing"]["entities"]

    assert "Audited" not in entities
    assert entities["Ticket"]["hooks"] == ["Stamps"]
    assert entities["Ticket"]["purpose"] == "A ticket nobody tags."
    assert [one["name"] for one in entities["Unseen"]["record_rules"]] == ["all unseen"]


def test_a_class_whose_docstring_reaches_column_zero_is_still_read(monkeypatch):
    billing, payments = composed(monkeypatch)

    @billing.feature(CommandForget)
    class Forget(Feature):
        """Forgets a key
        written at column zero."""

        def execute(self, dto: CommandForget) -> None:
            with self.repository.context() as repository:
                repository.get(dto.key)

    forget = architecture_of([billing, payments])["contexts"]["billing"]["use_cases"][
        "billing.CommandForget"
    ]

    assert forget["source_read"] is True
    assert forget["reads"] == ["repository"]
    assert forget["purpose"] == "Forgets a key written at column zero."
    assert forget["location"].endswith(
        f"test_architecture.py:{inspect.getsourcelines(Forget)[1]}"
    )


def test_the_command_line_takes_a_registry_or_any_collection_of_buses(monkeypatch, capsys):
    billing, payments = composed(monkeypatch)
    registry = Registry()
    registry.add(billing)
    monkeypatch.setattr(
        sys.modules[__name__],
        "COMPOSED",
        {"all": registry, "more": (payments,)}.values(),
        raising=False,
    )

    assert main(["architecture", f"{__name__}:COMPOSED"]) == 0
    assert json.loads(capsys.readouterr().out) == architecture_of([billing, payments])


def test_a_hook_package_that_imports_a_model_counts_it_on_the_first_map(
    monkeypatch, tmp_path
):
    """The hook package walks before the snapshot: the model it imports is there at once, and
    the second map is the first."""
    package = tmp_path / "late_hooks_pkg"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "stamps.py").write_text(
        "from sincpro_framework.ddd import ActiveRecordMixin, Entity\n"
        "from tests.entrypoints.test_architecture import BillingModel, Invoice\n\n\n"
        "class Late(BillingModel, Entity):\n"
        "    pass\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    billing, payments = composed(monkeypatch)
    billing.dynamic_dep_registry["repository"].hooks._package = "late_hooks_pkg"
    billing.dynamic_dep_registry["repository"].hooks._loaded = False

    first = architecture_of([billing, payments])

    assert first == architecture_of([billing, payments])
    assert first["contexts"]["billing"]["entities"]["Late"]["active_record"] is True


class CommandArchive(DataTransferObject):
    invoice_id: str


def test_a_gateway_adds_how_each_use_case_is_reached_and_which_none_serves(monkeypatch):
    billing, payments = composed(monkeypatch)

    @billing.feature(CommandArchive)
    @rest.post("/invoices/archive")
    class Archive(Feature):
        def execute(self, dto: CommandArchive) -> None:
            return None

    api = FastApiGateway([billing, payments])

    architecture = architecture_of(api)
    use_cases = architecture["contexts"]["billing"]["use_cases"]

    assert [
        (one["gateway"], one["method"])
        for one in use_cases["billing.CommandArchive"]["exposed"]
    ] == [("FastApiGateway", "POST")]
    assert use_cases["billing.CommandArchive"]["exposed"][0]["path"].endswith(
        "/invoices/archive"
    )
    assert use_cases["billing.CommandRemindCustomer"]["exposed"] == []
    exposure = architecture["summary"]["exposure"]
    assert exposure["served"] == 1
    assert "billing.CommandRemindCustomer" in exposure["internal"]
    assert architecture_of([billing, payments])["summary"]["exposure"] is None


def test_each_use_case_says_the_shape_of_its_command_and_its_answer(monkeypatch):
    billing, payments = composed(monkeypatch)

    use_cases = architecture_of([billing, payments])["contexts"]["billing"]["use_cases"]

    assert use_cases["billing.CommandIssueInvoice"]["command"] == {
        "class": "CommandIssueInvoice",
        "fields": {"customer": "str", "total": "int"},
    }
    assert (
        use_cases["billing.CommandIssueInvoice"]["response"]["class"]
        == "ResponseIssueInvoice"
    )
    assert use_cases["billing.CommandRemindCustomer"]["response"] == {
        "class": "None",
        "fields": {},
    }
    assert use_cases["billing.CommandIssueInvoice"]["replaces"] == []


def test_a_review_can_focus_on_one_context(monkeypatch, capsys):
    """The map seen from payments: its context alone, the edges and problems that touch it, the
    composition's summary kept."""
    billing, payments = composed(monkeypatch)
    monkeypatch.setattr(sys.modules[__name__], "COMPOSED", [billing, payments], raising=False)
    whole = architecture_of([billing, payments])

    seen = focused(whole, "payments")

    assert list(seen["contexts"]) == ["payments"] and seen["focus"] == "payments"
    assert all("payments" in (one["from"], one["to"]) for one in seen["integrations"])
    assert seen["summary"] == whole["summary"]
    assert (
        main(
            [
                "architecture",
                "--review",
                "--full",
                "--context",
                "payments",
                f"{__name__}:COMPOSED",
            ]
        )
        == 0
    )
    printed = capsys.readouterr().out
    assert json.loads(printed.partition("Architecture map:\n")[2]) == seen
    with pytest.raises(ProgrammingError, match="no context 'shipping'"):
        focused(whole, "shipping")


class QueryOverdue(DataTransferObject):
    pass


def test_a_model_classmethod_reads_and_a_staticmethod_that_builds_a_criteria_does_not(
    monkeypatch,
):
    billing, payments = composed(monkeypatch)

    @billing.feature(QueryOverdue)
    class Overdue(Feature):
        def execute(self, dto: QueryOverdue) -> None:
            Invoice.filter_overdue()
            Payment.settled()

    overdue = architecture_of([billing, payments])["contexts"]["billing"]["use_cases"][
        "billing.QueryOverdue"
    ]

    assert overdue["models"] == [{"context": "payments", "entity": "Payment"}]


class OpenReview(InteractionCommand):
    """``id``: the invoice's."""


class ApproveInvoice(InteractionCommand):
    pass


class RejectInvoice(InteractionCommand):
    reason: str


def test_an_interaction_is_read_per_operation_with_the_helpers_each_one_calls(monkeypatch):
    """Opening a review only reads; approving writes the invoice a helper fetched — known by
    the helper's return annotation —; rejecting hands its write to a Feature. Each operation
    says its own facts, its own docstring and where its method is."""
    billing, payments = composed(monkeypatch)

    @billing.interaction
    class ReviewInvoice(Interaction[NoteState]):
        """Approve or reject an issued invoice."""

        def _invoice(self, id: str | None) -> Invoice:
            found = Invoice.get(id or "")
            assert found is not None
            return found

        @billing.interaction.operation
        def start(self, dto: OpenReview) -> None:
            self.state.text = self._invoice(dto.id).customer

        @billing.interaction.operation
        def approve(self, dto: ApproveInvoice) -> None:
            """Approved: its total stands, and the payments context is asked what it owes."""
            with self.repository.context() as repository:
                invoice = self._invoice(dto.id)
                repository.save(invoice)
                self.payments(QueryPaidAmount(invoice_id=invoice.id), ResponsePaidAmount)

        @billing.interaction.operation
        def reject(self, dto: RejectInvoice) -> None:
            """
            1. The reason, as the customer reads it.
            2. The rejection, through its Feature.
            """
            self.feature_bus(CommandRemindCustomer(invoice_id=dto.id or ""))

    use_cases = architecture_of([billing, payments])["contexts"]["billing"]["use_cases"]

    opened = use_cases["billing.OpenReview"]
    assert (opened["writes"], opened["calls"], opened["writes_models"]) == (0, [], [])
    assert opened["models"] == [{"context": "billing", "entity": "Invoice"}]
    assert (
        opened["purpose"] == "Approve or reject an issued invoice."
    )  # the DTO documents a field
    approved = use_cases["billing.ApproveInvoice"]
    assert approved["writes"] == 1
    assert approved["writes_models"] == [{"context": "billing", "entity": "Invoice"}]
    assert [one["command"] for one in approved["calls"]] == ["payments.QueryPaidAmount"]
    assert approved["delegates_to_feature"] is False
    assert approved["purpose"] == (
        "Approved: its total stands, and the payments context is asked what it owes."
    )
    line = inspect.getsourcelines(ReviewInvoice.approve)[1]
    assert approved["location"] == f"tests/entrypoints/test_architecture.py:{line}"
    rejected = use_cases["billing.RejectInvoice"]
    assert (rejected["writes"], rejected["delegates_to_feature"]) == (0, True)
    assert rejected["purpose"] == "Approve or reject an issued invoice."  # steps say how
    problems = architecture_of([billing, payments])["problems"]
    assert any(
        "billing.ReviewInvoice writes inside its operations" in one for one in problems
    )


def test_an_operation_the_framework_generates_says_its_shapes_and_where_it_is(monkeypatch):
    billing, payments = composed(monkeypatch)

    generated = architecture_of([billing, payments])["contexts"]["billing"]["use_cases"][
        "billing.NoteOnInvoiceRead"
    ]

    assert generated["operation"]["generated"] is True
    assert generated["command"]["class"] == "NoteOnInvoiceRead"
    assert generated["response"] is not None
    assert generated["location"].startswith("tests/entrypoints/test_architecture.py:")


@dataclass
class Receipt(BillingModel, Entity):
    """A receipt printed for a paid invoice."""

    number: int = 0
    """The next of the series, never reused."""
    printed_for: str = ""


def test_an_entity_lists_its_fields_with_the_docstring_under_each(monkeypatch):
    billing, payments = composed(monkeypatch)

    receipt = architecture_of([billing, payments])["contexts"]["billing"]["entities"][
        "Receipt"
    ]

    assert receipt["fields"] == {
        "number": {"type": "int", "purpose": "The next of the series, never reused."},
        "printed_for": {"type": "str", "purpose": None},
    }
    assert receipt["event_log"] is False


@dataclass(kw_only=True)
class BillingFact(DomainEvent):
    """Every fact of billing, in one table."""

    name = "tests.architecture.billing.v1.fact"


class QueryBillingFacts(DataTransferObject):
    pass


def test_an_event_table_is_told_apart_from_the_aggregates(monkeypatch):
    billing, payments = composed(monkeypatch)

    @billing.feature(QueryBillingFacts)
    @entity_tags(BillingFact)
    class BillingFacts(Feature):
        def execute(self, dto: QueryBillingFacts) -> None:
            return None

    architecture = architecture_of([billing, payments])

    assert architecture["contexts"]["billing"]["entities"]["BillingFact"]["event_log"] is True
    assert architecture["summary"]["entities"]["event_logs"] == 1


def test_a_rule_on_another_context_s_entity_is_told_in_that_context_alone(monkeypatch):
    """One guard shared by both buses: the rule on Payment is payments', and billing — whose
    use cases are never tagged with Payment — does not list it."""
    billing, payments = composed(monkeypatch)
    auth = AccessControl.of(billing)
    assert auth is not None
    auth.on(payments)
    auth.record_rule(Payment, granted_by=BillingPermission.SUPERVISE, name="every payment")

    contexts = architecture_of([billing, payments])["contexts"]

    assert "Payment" not in contexts["billing"]["entities"]
    assert contexts["payments"]["entities"]["Payment"]["record_rules"][0]["name"] == (
        "every payment"
    )


def test_the_summary_names_the_use_cases_tagged_with_no_entity(monkeypatch):
    billing, payments = composed(monkeypatch)

    summary = architecture_of([billing, payments])["summary"]["use_cases"]

    assert summary["untagged"] == len(summary["untagged_use_cases"])
    assert "billing.QueryUnpaidInvoices" in summary["untagged_use_cases"]


@dataclass
class Stamped:
    """Who stamped a record, for any aggregate that is stamped."""

    stamped_by: str = ""
    """The account that stamped it."""


@dataclass
class StampedNote(Stamped, BillingModel, Entity):
    text: str = ""


class CommandStampBoth(DataTransferObject):
    text: str


def test_a_mixin_s_fields_say_where_they_come_from_and_a_list_saved_is_written(monkeypatch):
    billing, payments = composed(monkeypatch)

    @billing.feature(CommandStampBoth)
    class StampBoth(Feature):
        def execute(self, dto: CommandStampBoth) -> None:
            note = StampedNote(text=dto.text)
            receipt = Receipt(printed_for=dto.text)
            with self.repository.context() as repository:
                repository.save([note, receipt])

    billing_map = architecture_of([billing, payments])["contexts"]["billing"]

    note = billing_map["entities"]["StampedNote"]
    assert note["mixins"] == ["Stamped"]
    assert note["fields"]["stamped_by"] == {
        "type": "str",
        "purpose": "The account that stamped it.",
        "declared_in": "Stamped",
    }
    assert "declared_in" not in note["fields"]["text"]
    assert billing_map["use_cases"]["billing.CommandStampBoth"]["writes_models"] == [
        {"context": "billing", "entity": "Receipt"},
        {"context": "billing", "entity": "StampedNote"},
    ]


class ReadTotals(InteractionCommand):
    pass


class StampTotals(InteractionCommand):
    pass


def test_an_inherited_operation_is_read_on_the_class_that_defines_it(monkeypatch):
    """A base marks the read; the registered interaction inherits it and adds a write: the
    read is read on the base, and tells none of the write."""
    billing, payments = composed(monkeypatch)

    class TotalsReview(Interaction[NoteState]):
        @billing.interaction.operation
        def read_totals(self, dto: ReadTotals) -> None:
            """What the invoices add up to, read and never written."""
            self.state.text = str(len(list(Invoice.fetch_all())))

    @billing.interaction
    class StampedTotals(TotalsReview):
        @billing.interaction.operation
        def stamp(self, dto: StampTotals) -> None:
            self.repository.save(Invoice(customer="stamped"))

    use_cases = architecture_of([billing, payments])["contexts"]["billing"]["use_cases"]

    read = use_cases["billing.ReadTotals"]
    assert (read["writes"], read["writes_models"]) == (0, [])
    assert read["models"] == [{"context": "billing", "entity": "Invoice"}]
    assert read["purpose"] == "What the invoices add up to, read and never written."
    stamped = use_cases["billing.StampTotals"]
    assert stamped["writes_models"] == [{"context": "billing", "entity": "Invoice"}]


@dataclass
class Ledger(Entity):
    """A ledger kept through the repository alone — no Active Record."""

    line: str = ""


class CommandKeepLedger(DataTransferObject):
    line: str


def test_each_method_keeps_its_own_locals_and_a_repository_write_needs_no_active_record(
    monkeypatch,
):
    """`record` is an Invoice in `execute` and a Receipt in the helper: the save in `execute`
    writes an Invoice. A ledger with no Active Record binding is still what the repository
    saves."""
    billing, payments = composed(monkeypatch)

    @billing.feature(CommandKeepLedger)
    class KeepLedger(Feature):
        def _receipt(self) -> None:
            record = Receipt()
            record.number = 1

        def execute(self, dto: CommandKeepLedger) -> None:
            record = Invoice(customer=dto.line)
            self._receipt()
            with self.repository.context() as repository:
                repository.save(record)
                repository.save(Ledger(line=dto.line))

    written = architecture_of([billing, payments])["contexts"]["billing"]["use_cases"][
        "billing.CommandKeepLedger"
    ]["writes_models"]

    assert written == [
        {"context": "billing", "entity": "Invoice"},
        {"context": "billing", "entity": "Ledger"},
    ]


@dataclass
class Described:
    status: str = ""
    """What the mixin meant by it."""


@dataclass
class Redeclared(Described, BillingModel, Entity):
    status: int = 0  # type: ignore[assignment]


def test_a_field_an_entity_redeclares_is_its_own_with_its_own_docstring(monkeypatch):
    billing, payments = composed(monkeypatch)

    fields = architecture_of([billing, payments])["contexts"]["billing"]["entities"][
        "Redeclared"
    ]["fields"]

    assert fields["status"] == {"type": "int", "purpose": None}


def test_a_rule_another_context_tags_stays_where_its_guard_is(monkeypatch):
    """Payments tags a ledger with no Active Record and has no guard; Billing's guard rules it:
    the rule is told once, in billing."""
    billing, payments = composed(monkeypatch)
    auth = AccessControl.of(billing)
    assert auth is not None

    @payments.feature(CommandKeepLedger)
    @entity_tags(Ledger)
    class KeepLedgerThere(Feature):
        def execute(self, dto: CommandKeepLedger) -> None:
            return None

    auth.record_rule(Ledger, granted_by=BillingPermission.SUPERVISE, name="every ledger")

    contexts = architecture_of([billing, payments])["contexts"]

    told = [
        name
        for name, context in contexts.items()
        for entity, described in context["entities"].items()
        if entity == "Ledger" and described.get("record_rules")
    ]
    assert told == ["billing"]


def test_a_helper_a_subclass_overrides_is_read_where_python_dispatches_it(monkeypatch):
    """The base's operation calls `self._persist()`; the registered subclass overrides it to
    write: the operation writes, read from the override, its location still the base's."""
    billing, payments = composed(monkeypatch)

    class PersistingReview(Interaction[NoteState]):
        def _persist(self) -> None:
            return None

        @billing.interaction.operation
        def read_totals(self, dto: ReadTotals) -> None:
            self._persist()

    @billing.interaction
    class SavingReview(PersistingReview):
        def _persist(self) -> None:
            self.repository.save(Invoice(customer="saved"))

    read = architecture_of([billing, payments])["contexts"]["billing"]["use_cases"][
        "billing.ReadTotals"
    ]

    assert (read["writes"], read["writes_models"]) == (
        1,
        [{"context": "billing", "entity": "Invoice"}],
    )
    line = PersistingReview.read_totals.__code__.co_firstlineno
    assert read["location"].endswith(f":{line - 1}") or read["location"].endswith(f":{line}")


def test_a_write_reached_through_super_is_counted(monkeypatch):
    """The override calls `super()._persist()`: the base's save is what runs, and it counts."""
    billing, payments = composed(monkeypatch)

    class SavingBase(Interaction[NoteState]):
        def _persist(self) -> None:
            self.repository.save(Invoice(customer="saved"))

        @billing.interaction.operation
        def read_totals(self, dto: ReadTotals) -> None:
            self._persist()

    @billing.interaction
    class LoggingReview(SavingBase):
        def _persist(self) -> None:
            self.state.text = "persisting"
            super()._persist()

    read = architecture_of([billing, payments])["contexts"]["billing"]["use_cases"][
        "billing.ReadTotals"
    ]

    assert (read["writes"], read["writes_models"]) == (
        1,
        [{"context": "billing", "entity": "Invoice"}],
    )


class Root(Interaction[NoteState]):
    def _persist(self) -> None:
        return None


class Middle(Root):
    def _persist(self) -> None:
        self.repository.save(Invoice(customer="middle"))


def test_super_naming_its_class_starts_past_that_class(monkeypatch):
    """`super(Middle, self)._persist()` runs Root's, which writes nothing; `super()` from Leaf
    runs Middle's, which writes."""
    billing, payments = composed(monkeypatch)

    @billing.interaction
    class Leaf(Middle):
        @billing.interaction.operation
        def read_totals(self, dto: ReadTotals) -> None:
            super(Middle, self)._persist()

        @billing.interaction.operation
        def stamp(self, dto: StampTotals) -> None:
            super()._persist()

    use_cases = architecture_of([billing, payments])["contexts"]["billing"]["use_cases"]

    assert use_cases["billing.ReadTotals"]["writes"] == 0
    assert use_cases["billing.StampTotals"]["writes"] == 1


@dataclass(kw_only=True)
class LineSettled(DomainEvent):
    name = "tests.architecture.line.v1.settled"


@dataclass(kw_only=True)
class LineWaived(DomainEvent):
    name = "tests.architecture.line.v1.waived"


@dataclass(kw_only=True)
class RateCorrected(DomainEvent):
    name = "tests.architecture.rate.v1.corrected"


class LedgerModel(ActiveRecordMixin):
    """Bound only by the tests that read the ledger, so no other map lists its models."""


def with_ledger(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[UseFramework, UseFramework]:
    billing, payments = composed(monkeypatch)
    monkeypatch.setattr(LedgerModel, "_bound_repository", None, raising=False)
    billing.configure_active_record_model(LedgerModel, MemoryRepository())
    return billing, payments


@dataclass
class Line(LedgerModel, Entity):
    amount: int = 0

    def settle(self, waived: bool) -> None:
        fact = LineWaived if waived else LineSettled
        self.record(fact())


@dataclass
class Rate(LedgerModel, ChangeTrackingMixin, Entity):
    change_event = RateCorrected
    amount: int = 0


@dataclass
class Bill(LedgerModel, Entity):
    lines: EntityCollection[Line] = field(default_factory=EntityCollection)

    def settle_all(self) -> None:
        for line in self.lines:
            line.settle(False)

    @classmethod
    def opened(cls) -> "Bill":
        """A bill with no lines yet: built, never read."""
        return cls()


class Selection(DataTransferObject):
    ids: list[str] = []

    def open_lines(self) -> tuple[EntityCollection[Line], int]:
        found = Line.fetch_all()
        return EntityCollection(list(found)), 0

    def issuing(self) -> CommandIssueInvoice:
        return CommandIssueInvoice(customer="", total=0)


class CommandSettleBill(DataTransferObject):
    bill_id: str
    selection: Selection = Selection()


class CommandSettleLines(DataTransferObject):
    selection: Selection = Selection()


class CommandSetRate(DataTransferObject):
    amount: int


class QueryOpenBills(Query):
    pass


class ResponseOpenBills(ResponsePaginatedQuery):
    ids: list[str] = []


def test_what_a_use_case_saves_is_known_from_the_annotations_it_reaches(monkeypatch):
    """`bill.lines` is an `EntityCollection[Line]`, `selection.open_lines()` answers Line, a
    filtered collection keeps its element: each save writes Line, and each read reads it."""
    billing, payments = with_ledger(monkeypatch)

    @billing.feature(CommandSettleBill)
    class SettleBill(Feature):
        def execute(self, dto: CommandSettleBill) -> None:
            bill = Bill.get(dto.bill_id)
            assert bill is not None
            lines = bill.lines
            with self.repository.context() as repository:
                repository.save(lines.filtered(lambda one: one.amount > 0))

    @billing.feature(CommandSettleLines)
    class SettleLines(Feature):
        def execute(self, dto: CommandSettleLines) -> None:
            open_lines, _skipped = dto.selection.open_lines()
            with self.repository.context() as repository:
                repository.save(open_lines)

    use_cases = architecture_of([billing, payments])["contexts"]["billing"]["use_cases"]
    bill, lines = (
        use_cases["billing.CommandSettleBill"],
        use_cases["billing.CommandSettleLines"],
    )

    assert bill["writes_models"] == [{"context": "billing", "entity": "Line"}]
    assert [one["entity"] for one in bill["models"]] == ["Bill", "Line"]
    assert lines["writes_models"] == [{"context": "billing", "entity": "Line"}]
    assert [one["entity"] for one in lines["models"]] == ["Line"]


def test_the_events_an_entity_method_records_are_the_use_case_s(monkeypatch):
    """`bill.settle_all()` calls `line.settle()` on each line, which records one of two events
    by a local bound to either: the use case emits both."""
    billing, payments = with_ledger(monkeypatch)

    @billing.feature(CommandSettleBill)
    class SettleBill(Feature):
        def execute(self, dto: CommandSettleBill) -> None:
            bill = Bill.get(dto.bill_id)
            assert bill is not None
            bill.settle_all()

    context = architecture_of([billing, payments])["contexts"]["billing"]

    assert context["use_cases"]["billing.CommandSettleBill"]["records"] == [
        "tests.architecture.line.v1.settled",
        "tests.architecture.line.v1.waived",
    ]
    assert context["entities"]["Line"]["records"] == [
        "tests.architecture.line.v1.waived",
        "tests.architecture.line.v1.settled",
    ]


def test_a_change_event_the_project_names_is_emitted_by_who_saves_its_entity(monkeypatch):
    billing, payments = with_ledger(monkeypatch)

    @billing.feature(CommandSetRate)
    class SetRate(Feature):
        def execute(self, dto: CommandSetRate) -> None:
            rate = Rate(amount=dto.amount)
            rate.save()

    context = architecture_of([billing, payments])["contexts"]["billing"]

    assert context["entities"]["Rate"]["records"] == ["tests.architecture.rate.v1.corrected"]
    assert context["use_cases"]["billing.CommandSetRate"]["records"] == [
        "tests.architecture.rate.v1.corrected"
    ]
    assert context["events"]["tests.architecture.rate.v1.corrected"]["recorded_by"] == [
        "Rate"
    ]


def test_a_command_a_helper_builds_or_handed_a_bus_is_a_call(monkeypatch):
    """`self.billing(dto.selection.issuing())`: the helper's annotation names the Command;
    `QueryOpenBills().pages(self.billing, …)`: the Query is handed the bus that answers it."""
    billing, payments = with_ledger(monkeypatch)

    @payments.feature(CommandSettleLines)
    class Settle(Feature):
        def execute(self, dto: CommandSettleLines) -> None:
            self.billing(dto.selection.issuing())
            for _page in QueryOpenBills().pages(self.billing, ResponseOpenBills):
                pass

    calls = architecture_of([billing, payments])["contexts"]["payments"]["use_cases"][
        "payments.CommandSettleLines"
    ]["calls"]

    assert sorted(one["command"] for one in calls) == [
        "billing.CommandIssueInvoice",
        "billing.QueryOpenBills",
    ]


class ResponseEditLine(ResponseEdit):
    line: Line


class CommandEditLine(Edit[Line, ResponseEditLine]):
    pass


def test_an_edit_the_framework_writes_is_a_write_of_its_entity(monkeypatch):
    billing, payments = with_ledger(monkeypatch)

    @billing.feature([CommandEditLine])
    class Lines(EntityEdits[Line]):
        pass

    edit = architecture_of([billing, payments])["contexts"]["billing"]["use_cases"][
        "billing.CommandEditLine"
    ]

    assert (edit["writes"], edit["writes_models"]) == (
        1,
        [{"context": "billing", "entity": "Line"}],
    )


class CommandOpenBill(DataTransferObject):
    total: int


def test_a_classmethod_that_only_builds_a_record_reads_nothing(monkeypatch):
    """`Bill.opened(…)` builds a record — no read —; `Payment.settled()` asks Active Record."""
    billing, payments = with_ledger(monkeypatch)

    @billing.feature(CommandOpenBill)
    class OpenBill(Feature):
        def execute(self, dto: CommandOpenBill) -> None:
            bill = Bill.opened()
            bill.save()

    opened = architecture_of([billing, payments])["contexts"]["billing"]["use_cases"][
        "billing.CommandOpenBill"
    ]

    assert opened["models"] == []
    assert opened["writes_models"] == [{"context": "billing", "entity": "Bill"}]


@dataclass(kw_only=True)
class TariffChanged(DomainEvent):
    name = "tests.architecture.tariff.v1.changed"


@dataclass(kw_only=True)
class TariffRemoved(DomainEvent):
    name = "tests.architecture.tariff.v1.removed"


@dataclass
class Tariff(LedgerModel, ChangeTrackingMixin, Entity):
    change_event = TariffChanged
    delete_event = TariffRemoved
    amount: int = 0


class CommandDropTariff(DataTransferObject):
    tariff_id: str


def test_a_use_case_emits_the_event_its_way_of_writing_records(monkeypatch):
    """Saving a tracked entity records its `change_event`, removing it its `delete_event`: the
    entity names both, each use case only its own."""
    billing, payments = with_ledger(monkeypatch)

    @billing.feature(CommandSetRate)
    class SetTariff(Feature):
        def execute(self, dto: CommandSetRate) -> None:
            tariff = Tariff(amount=dto.amount)
            tariff.save()

    @billing.feature(CommandDropTariff)
    class DropTariff(Feature):
        def execute(self, dto: CommandDropTariff) -> None:
            tariff = Tariff.get(dto.tariff_id)
            with self.repository.context() as repository:
                repository.remove(tariff)

    context = architecture_of([billing, payments])["contexts"]["billing"]

    assert context["entities"]["Tariff"]["records"] == [
        "tests.architecture.tariff.v1.changed",
        "tests.architecture.tariff.v1.removed",
    ]
    assert context["use_cases"]["billing.CommandSetRate"]["records"] == [
        "tests.architecture.tariff.v1.changed"
    ]
    assert context["use_cases"]["billing.CommandDropTariff"]["records"] == [
        "tests.architecture.tariff.v1.removed"
    ]


@dataclass
class Receipt2(LedgerModel, ChangeTrackingMixin, Entity):
    change_event = LineSettled
    delete_event = LineWaived
    total: int = 0


class CommandSwapRecords(DataTransferObject):
    receipt_id: str


def test_each_write_records_the_event_of_its_own_entity_and_way(monkeypatch):
    """Saving a Tariff and removing a Receipt: the Tariff's change, the Receipt's removal —
    never the Tariff's removal nor the Receipt's change. `record=` names what is written too.
    """
    billing, payments = with_ledger(monkeypatch)

    @billing.feature(CommandSwapRecords)
    class SwapRecords(Feature):
        def execute(self, dto: CommandSwapRecords) -> None:
            receipt = Receipt2.get(dto.receipt_id)
            with self.repository.context() as repository:
                repository.save(record=Tariff(amount=1))
                repository.remove(receipt)

    swap = architecture_of([billing, payments])["contexts"]["billing"]["use_cases"][
        "billing.CommandSwapRecords"
    ]

    assert [one["entity"] for one in swap["writes_models"]] == ["Receipt2", "Tariff"]
    assert swap["records"] == [
        "tests.architecture.line.v1.waived",
        "tests.architecture.tariff.v1.changed",
    ]


class ResponseGetLine(ResponseRecord):
    line: Line


class QueryGetLine(Get[Line, ResponseGetLine]):
    pass


def test_a_framework_operation_reads_and_writes_its_own_entity_not_its_tags(monkeypatch):
    """Tagged with Bill as well, the handler's get still loads Line and its edit saves Line."""
    billing, payments = with_ledger(monkeypatch)

    @billing.feature([QueryGetLine, CommandEditLine])
    @entity_tags(Line, Bill)
    class Lines(EntityEdits[Line]):
        pass

    use_cases = architecture_of([billing, payments])["contexts"]["billing"]["use_cases"]

    assert [one["entity"] for one in use_cases["billing.QueryGetLine"]["models"]] == ["Line"]
    assert [
        one["entity"] for one in use_cases["billing.CommandEditLine"]["writes_models"]
    ] == ["Line"]


@dataclass
class Ping(LedgerModel, Entity):
    def ping(self, more: bool) -> None:
        self.record(LineSettled())
        if more:
            Pong().pong(False)


@dataclass
class Pong(LedgerModel, Entity):
    def pong(self, more: bool) -> None:
        self.record(LineWaived())
        if more:
            Ping().ping(False)


def test_methods_that_call_each_other_each_emit_both_events_whichever_is_read_first():
    from sincpro_framework.entrypoints.services.architecture import _method_emits

    assert set(_method_emits(Ping, "ping")) == {LineSettled, LineWaived}
    assert set(_method_emits(Pong, "pong")) == {LineSettled, LineWaived}
