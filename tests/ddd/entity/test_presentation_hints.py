"""The form hints an entity publishes: what a screen shows read-only, asks for, starts with,
and shows only while something holds.

They are defaults for whoever builds a client, never rules: a component that says otherwise
wins, and the framework refuses nothing because of them. The cases below are an invoicing
screen — a draft and a confirmed invoice, paid in cash or by card — read the way a client reads
it: the definition as JSON, each condition rebuilt and evaluated over the record.
"""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

import pytest

from sincpro_framework import UseFramework, exceptions
from sincpro_framework.context import use_context
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    All,
    Condition,
    EntityReads,
    Get,
    Presentation,
    ResponseRecord,
    When,
    compute,
    computed,
)
from sincpro_framework.ddd import exceptions as ddd_exceptions
from sincpro_framework.ddd.criteria import (
    Evaluation,
    FromContext,
    MeasureFunction,
    Node,
    Operator,
    Today,
)
from sincpro_framework.ddd.criteria.domain.expression import (
    Any_,
)
from sincpro_framework.ddd.entity import Entity
from sincpro_framework.ddd.entity.declarations import presentation_of
from sincpro_framework.ddd.entity.entity_meta import Meta
from sincpro_framework.ddd.metamodel import StoreFacts, contract_of, description_of
from sincpro_framework.ddd.reads.reads import states_of
from sincpro_framework.ddd.repositories import Hook, Hooks


class InvoiceState(StrEnum):
    DRAFT = "draft"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"


class Payment(StrEnum):
    CASH = "cash"
    CARD = "card"
    TRANSFER = "transfer"


@dataclass
class Partner(Entity):
    name: str
    city: str = ""
    email: str | None = None


@dataclass
class Invoice(Entity):
    partner_id: str
    number: str = "/"
    state: InvoiceState = InvoiceState.DRAFT
    payment: Payment = Payment.CASH
    card_reference: str = ""
    bank_account: str = ""
    currency_id: str = "BOB"
    amount: Decimal = Decimal("0")
    notes: list[str] = field(default_factory=list)

    @classmethod
    def DEFAULT_DISPLAY(cls) -> str:
        return "number"

    presentation = Presentation["Invoice"](
        readonly=lambda i: (i.number, i.state),
        readonly_when=lambda i: (
            When(
                Condition.on(i.state, Operator.NE, InvoiceState.DRAFT), i.partner_id, i.amount
            ),
        ),
        required_when=lambda i: (
            When(Condition.on(i.payment, Operator.EQ, Payment.CARD), i.card_reference),
            When(Condition.on(i.payment, Operator.EQ, Payment.TRANSFER), i.bank_account),
        ),
        visible_when=lambda i: (
            When(Condition.on(i.payment, Operator.EQ, Payment.CARD), i.card_reference),
            When(Condition.on(i.payment, Operator.EQ, Payment.TRANSFER), i.bank_account),
        ),
    )


def as_the_client_reads(meta: Meta) -> dict[str, dict[str, Any]]:
    """The definition the way a screen receives it: JSON, not Python objects."""
    return meta.model_dump(mode="json")["fields"]


def holds(published: dict[str, Any] | None, record: Any) -> bool:
    """What a client does with a published condition: rebuild it, read each value as its
    field's type (an amount travels as the text `"0"`), and evaluate it over the record.
    `None` means no condition: the hint is off."""
    if published is None:
        return False
    read, dropped = description_of(type(record), StoreFacts(identity="id")).accept(
        Node.read(published)
    )
    assert not dropped, dropped
    return Evaluation.matches(record, read)


# ---------------------------------------------------------------------------------------------
# What is published with nothing declared
# ---------------------------------------------------------------------------------------------


def test_with_nothing_declared_the_structure_says_what_a_form_needs():
    fields = as_the_client_reads(description_of(Partner, StoreFacts(identity="id")))

    assert [name for name, one in fields.items() if one["readonly"]] == [
        "id",
        "created_at",
        "updated_at",
        "version",
    ]
    assert [name for name, one in fields.items() if one["required"]] == ["name"]
    assert fields["city"]["default"] == ""
    assert fields["email"]["required"] is False
    assert fields["id"]["default"] is None


def test_the_defaults_a_new_invoice_form_starts_with():
    fields = as_the_client_reads(description_of(Invoice, StoreFacts(identity="id")))

    assert {
        name: one["default"] for name, one in fields.items() if one["default"] is not None
    } == {
        "version": 0,
        "number": "/",
        "state": "draft",
        "payment": "cash",
        "card_reference": "",
        "bank_account": "",
        "currency_id": "BOB",
        "amount": "0",
    }
    assert fields["notes"]["default"] is None


@dataclass
class SaleOrder(Entity):
    customer_id: str
    customer_name: str
    total: Decimal = Decimal("0")
    paid: Decimal = Decimal("0")
    balance: Decimal = computed(
        sql=lambda t: t.total - t.paid,
        python=lambda self: self.total - self.paid,
        default=Decimal("0"),
    )

    @compute(lambda o: o.customer_name, depends=lambda o: o.customer_id)
    def customer_name_of(self) -> str:
        return f"customer {self.customer_id}"


def test_what_the_framework_computes_is_published_read_only_and_never_asked_for():
    fields = as_the_client_reads(description_of(SaleOrder, StoreFacts(identity="id")))
    states = states_of(SaleOrder(customer_id="c1", customer_name="customer c1"))

    computed_by_the_framework = ["customer_name", "balance"]
    assert all(fields[name]["readonly"] for name in computed_by_the_framework)
    assert all(states[name].readonly for name in computed_by_the_framework)
    assert not fields["customer_name"]["required"]
    assert not fields["customer_id"]["readonly"] and not states["customer_id"].readonly


@dataclass
class StockMove(Entity):
    product: str
    quantity: int = 0
    unit_cost: Decimal = Decimal("0")
    amount: Decimal = Decimal("0")

    presentation = Presentation["StockMove"](
        totals=lambda m: {m.quantity: MeasureFunction.SUM, m.amount: MeasureFunction.SUM}
    )


def test_a_list_adds_up_what_the_entity_says_and_nothing_else():
    fields = as_the_client_reads(description_of(StockMove, StoreFacts(identity="id")))

    assert {name: one["total"] for name, one in fields.items() if one["total"]} == {
        "quantity": "sum",
        "amount": "sum",
    }
    assert fields["unit_cost"]["total"] is None
    assert "sum" in fields["unit_cost"]["aggregates"]


def test_nothing_is_added_up_when_the_entity_declares_nothing():
    fields = as_the_client_reads(description_of(Partner, StoreFacts(identity="id")))

    assert all(one["total"] is None for one in fields.values())


def test_a_total_the_field_cannot_be_folded_with_is_refused_naming_what_it_takes():
    @dataclass
    class Shipment(Entity):
        carrier: str = ""
        weight: Decimal = Decimal("0")

        presentation = Presentation["Shipment"](
            totals=lambda s: {s.carrier: "sum", s.weight: "avg"}
        )

    with pytest.raises(
        exceptions.ProgrammingError,
        match="Shipment.presentation adds up carrier by sum; a text adds up by min, max",
    ):
        description_of(Shipment, StoreFacts(identity="id"))


def test_totals_are_written_as_a_mapping_of_field_to_function():
    @dataclass
    class Shipment(Entity):
        weight: Decimal = Decimal("0")

        presentation = Presentation["Shipment"](totals=lambda s: [s.weight])  # type: ignore[arg-type]

    with pytest.raises(
        exceptions.ProgrammingError, match="lambda i: {i.amount: MeasureFunction.SUM}"
    ):
        presentation_of(Shipment)


# ---------------------------------------------------------------------------------------------
# A form, simulated: the client evaluates what was published
# ---------------------------------------------------------------------------------------------


def test_a_draft_invoice_lets_the_partner_be_changed_and_a_confirmed_one_greys_it():
    fields = as_the_client_reads(description_of(Invoice, StoreFacts(identity="id")))
    draft = Invoice(partner_id="p1")
    confirmed = Invoice(partner_id="p1", number="F-0001", state=InvoiceState.CONFIRMED)

    assert holds(fields["partner_id"]["readonly_when"], draft) is False
    assert holds(fields["partner_id"]["readonly_when"], confirmed) is True
    assert holds(fields["amount"]["readonly_when"], confirmed) is True
    assert fields["number"]["readonly"] is True
    assert fields["partner_id"]["required"] is True


def test_the_card_reference_appears_and_is_asked_for_only_when_paying_by_card():
    fields = as_the_client_reads(description_of(Invoice, StoreFacts(identity="id")))
    cash = Invoice(partner_id="p1")
    card = Invoice(partner_id="p1", payment=Payment.CARD)
    transfer = Invoice(partner_id="p1", payment=Payment.TRANSFER)

    shown = {
        record.payment: [
            name
            for name, one in fields.items()
            if one["visible_when"] and holds(one["visible_when"], record)
        ]
        for record in (cash, card, transfer)
    }
    asked = {
        record.payment: [
            name for name, one in fields.items() if holds(one["required_when"], record)
        ]
        for record in (cash, card, transfer)
    }

    assert shown == {"cash": [], "card": ["card_reference"], "transfer": ["bank_account"]}
    assert asked == {"cash": [], "card": ["card_reference"], "transfer": ["bank_account"]}


@dataclass(kw_only=True)
class Task(Entity):
    """Its hints ask what is only known when they are read: who looks at it, and what day it is."""

    owner: str | None = None
    due: date | None = None
    starts_at: datetime | None = None
    note: str = ""
    reason: str = ""
    place: str = ""
    wanted_by: str = ""

    presentation = Presentation["Task"](
        readonly_when=lambda task: [
            When(Condition.on(task.owner, Operator.NE, FromContext(key="user_id")), task.note)
        ],
        required_when=lambda task: [
            When(Condition.on(task.due, Operator.LT, Today()), task.reason)
        ],
        visible_when=lambda task: [
            When(Condition.on(task.starts_at, Operator.LT, Today()), task.place),
            When(Condition.on(task.owner, Operator.EQ, None), task.wanted_by),
        ],
    )


def test_a_hint_may_ask_what_day_it_is_and_who_looks():
    long_ago, far_ahead = datetime(2020, 1, 1, tzinfo=UTC), datetime(2120, 1, 1, tzinfo=UTC)
    late = Task(owner="ana", due=long_ago.date(), starts_at=long_ago)
    ahead = Task(owner="beto", due=far_ahead.date(), starts_at=far_ahead)

    with use_context().scoped({"user_id": "ana"}):
        of_ana, of_beto = states_of(late), states_of(ahead)

    assert (of_ana["note"].readonly, of_beto["note"].readonly) == (False, True)
    assert (of_ana["reason"].required, of_beto["reason"].required) == (True, False)
    assert (of_ana["place"].visible, of_beto["place"].visible) == (True, False)


def test_a_hint_that_cannot_be_told_does_not_hold():
    """Nobody said who looks: the record is read all the same, and its note is not greyed."""
    assert states_of(Task(owner="ana"))["note"].readonly is False


def test_a_hint_may_ask_whether_a_field_holds_nothing():
    assert states_of(Task())["wanted_by"].visible is True
    assert states_of(Task(owner="ana"))["wanted_by"].visible is False


def test_a_field_without_a_visibility_condition_is_always_shown():
    fields = as_the_client_reads(description_of(Invoice, StoreFacts(identity="id")))

    assert fields["partner_id"]["visible_when"] is None
    assert fields["amount"]["visible_when"] is None


def test_what_the_client_evaluates_from_json_agrees_with_the_server_on_every_record():
    meta = description_of(Invoice, StoreFacts(identity="id"))
    published = as_the_client_reads(meta)
    records = [
        Invoice(partner_id="p", state=state, payment=payment)
        for state in InvoiceState
        for payment in Payment
    ]

    for name, one in meta.fields.items():
        for hint in ("readonly_when", "required_when", "visible_when"):
            on_server = getattr(one, hint)
            for record in records:
                assert holds(published[name][hint], record) == (
                    on_server is not None and Evaluation.matches(record, on_server)
                ), (name, hint, record.state, record.payment)


# ---------------------------------------------------------------------------------------------
# Composing conditions
# ---------------------------------------------------------------------------------------------


@dataclass
class Order(Entity):
    customer_id: str
    state: InvoiceState = InvoiceState.DRAFT
    payment: Payment = Payment.CASH
    discount: Decimal = Decimal("0")
    discount_reason: str = ""

    presentation = Presentation["Order"](
        required_when=lambda o: (
            When(
                All(
                    all=[
                        Condition.on(o.state, Operator.EQ, InvoiceState.DRAFT),
                        Condition.on(o.discount, Operator.GT, Decimal("0")),
                    ]
                ),
                o.discount_reason,
            ),
        ),
        readonly_when=lambda o: (
            When(
                Any_(
                    any=[
                        Condition.on(o.state, Operator.EQ, InvoiceState.CONFIRMED),
                        Condition.on(o.state, Operator.EQ, InvoiceState.CANCELLED),
                    ]
                ),
                o.discount,
            ),
            When(Condition.on(o.payment, Operator.EQ, Payment.CARD), o.discount),
        ),
    )


def test_a_reason_is_asked_only_for_a_discount_on_a_draft():
    fields = as_the_client_reads(description_of(Order, StoreFacts(identity="id")))
    reason = fields["discount_reason"]["required_when"]

    assert holds(reason, Order(customer_id="c", discount=Decimal("10"))) is True
    assert holds(reason, Order(customer_id="c")) is False
    assert (
        holds(
            reason,
            Order(customer_id="c", discount=Decimal("10"), state=InvoiceState.CONFIRMED),
        )
        is False
    )


def test_a_field_covered_twice_is_covered_while_either_holds():
    fields = as_the_client_reads(description_of(Order, StoreFacts(identity="id")))
    discount = fields["discount"]["readonly_when"]

    assert holds(discount, Order(customer_id="c")) is False
    assert holds(discount, Order(customer_id="c", state=InvoiceState.CANCELLED)) is True
    assert holds(discount, Order(customer_id="c", payment=Payment.CARD)) is True


# ---------------------------------------------------------------------------------------------
# Hints, never rules
# ---------------------------------------------------------------------------------------------


def test_nothing_refuses_a_write_because_of_a_hint():
    repository = MemoryRepository()
    invoice = Invoice(partner_id="p1", number="F-0001", state=InvoiceState.CONFIRMED)
    repository.save(invoice)

    invoice.partner_id = "p2"
    invoice.payment = Payment.CARD
    invoice.number = "F-0002"
    repository.save(invoice)

    stored = repository.get(Invoice, invoice.id)
    assert stored is not None
    assert (stored.partner_id, stored.card_reference, stored.number) == ("p2", "", "F-0002")


def test_a_project_that_wants_a_rule_writes_its_hook_and_reads_the_same_condition():
    """The recipe: the server keeps what the form shows by reading the published condition,
    so the rule is written once."""
    hooks = Hooks(None).inject(UseFramework("billing-hints", log_after_execution=False))

    @hooks.on(Invoice)
    class PaymentNeedsItsReference(Hook):
        def before_save(self, invoice: Invoice) -> None:
            for name, condition in presentation_of(Invoice).required_when.items():
                if Evaluation.matches(invoice, condition) and not getattr(invoice, name):
                    raise ddd_exceptions.ConstraintViolation(
                        f"{name} is required for this invoice"
                    )

    repository = MemoryRepository(hooks=hooks)

    repository.save(Invoice(partner_id="p1"))
    repository.save(
        Invoice(partner_id="p1", payment=Payment.CARD, card_reference="**** 4242")
    )
    with pytest.raises(ddd_exceptions.ConstraintViolation, match="card_reference"):
        repository.save(Invoice(partner_id="p1", payment=Payment.CARD))
    with pytest.raises(ddd_exceptions.ConstraintViolation, match="bank_account"):
        repository.save(Invoice(partner_id="p1", payment=Payment.TRANSFER))


# ---------------------------------------------------------------------------------------------
# Overriding, and what is refused when the class is read
# ---------------------------------------------------------------------------------------------


def test_a_subclass_declares_its_own_hints():
    @dataclass
    class CashSale(Invoice):
        presentation = Presentation["CashSale"](readonly=lambda s: (s.payment,))

    fields = as_the_client_reads(description_of(CashSale, StoreFacts(identity="id")))

    assert fields["payment"]["readonly"] is True
    assert fields["number"]["readonly"] is False
    assert fields["card_reference"]["visible_when"] is None


def test_a_condition_on_a_field_that_does_not_exist_is_refused_when_the_class_is_read():
    @dataclass
    class Broken(Entity):
        state: str = ""

        presentation = Presentation["Broken"](
            visible_when=lambda b: (When(Condition.on(b.stat, Operator.EQ, "x"), b.state),),  # type: ignore[attr-defined]
        )

    with pytest.raises(exceptions.ProgrammingError, match="stat"):
        description_of(Broken, StoreFacts(identity="id"))


def test_a_condition_written_with_a_name_the_entity_lacks_is_refused_even_as_plain_text():
    @dataclass
    class Typo(Entity):
        state: str = ""

        presentation = Presentation["Typo"](
            visible_when=lambda t: (When(Condition(field="stat", value="x"), t.state),),
        )

    with pytest.raises(
        exceptions.ProgrammingError, match="asks about stat, which is not a field of Typo"
    ):
        description_of(Typo, StoreFacts(identity="id"))


def test_a_condition_on_takes_a_name_and_nothing_else():
    assert Condition.on("state", Operator.EQ, "x") == Condition(field="state", value="x")

    with pytest.raises(ddd_exceptions.InvalidCriteria, match="read through the entity"):
        Condition.on(3, Operator.EQ, "x")


def test_a_condition_written_as_python_is_read_from_the_lambda():
    @dataclass
    class Loose(Entity):
        state: str = ""
        notes: str = ""

        presentation = Presentation["Loose"](
            readonly_when=lambda l: (When(l.state == "done", l.notes),),
        )

    described = description_of(Loose, StoreFacts(identity="id"))

    assert described.fields["notes"].readonly_when == Condition(field="state", value="done")


def test_a_condition_that_reads_no_field_is_refused_naming_it():
    @dataclass
    class Loose(Entity):
        state: str = ""
        notes: str = ""

        presentation = Presentation["Loose"](
            readonly_when=lambda l: (
                When("done", l.notes),  # pyright: ignore[reportArgumentType]
            ),
        )

    with pytest.raises(
        exceptions.ProgrammingError, match="is not an expression of the language"
    ):
        description_of(Loose, StoreFacts(identity="id"))


def test_a_hint_list_that_is_not_made_of_when_is_refused():
    @dataclass
    class Mixed(Entity):
        state: str = ""

        presentation = Presentation["Mixed"](
            visible_when=lambda m: (m.state,),  # type: ignore[arg-type,return-value]
        )

    with pytest.raises(exceptions.ProgrammingError, match="takes When"):
        description_of(Mixed, StoreFacts(identity="id"))


# ---------------------------------------------------------------------------------------------
# What a screen receives through the bus
# ---------------------------------------------------------------------------------------------


class ResponseInvoice(ResponseRecord):
    invoice: Invoice


class QueryGetInvoice(Get[Invoice, ResponseInvoice]):
    pass


def test_the_screen_gets_the_record_from_the_read_and_its_hints_from_the_contract():
    bus = UseFramework("billing-screen", log_after_execution=False)
    confirmed = Invoice(partner_id="p1", number="F-0001", state=InvoiceState.CONFIRMED)
    bus.add_dependency("repository", MemoryRepository().add(confirmed))

    @bus.feature(QueryGetInvoice)
    class InvoiceReads(EntityReads[Invoice]):
        pass

    answer = bus(QueryGetInvoice(id=confirmed.id), ResponseInvoice).model_dump(mode="json")
    contract = contract_of(Invoice)
    fields = {name: one["x-sincpro"] for name, one in contract["properties"].items()}

    assert answer["invoice"]["state"] == "confirmed"
    assert answer["model_version"] == contract["x-sincpro"]["version"]
    assert fields["number"]["readonly"] is True
    assert holds(fields["partner_id"]["readonly_when"], confirmed) is True
    assert fields["card_reference"]["visible_when"] == {
        "field": "payment",
        "operator": "=",
        "value": "card",
    }


def test_a_total_that_is_no_measure_fails_when_the_class_is_read():
    @dataclass
    class Shipment(Entity):
        weight: Decimal = Decimal("0")

        presentation = Presentation["Shipment"](totals=lambda s: {s.weight: "total"})

    with pytest.raises(exceptions.ProgrammingError, match="adds up weight by 'total'"):
        presentation_of(Shipment)


def test_a_percentile_is_no_total_it_needs_a_fraction():
    @dataclass
    class Shipment(Entity):
        weight: Decimal = Decimal("0")

        presentation = Presentation["Shipment"](
            totals=lambda s: {s.weight: MeasureFunction.PERCENTILE}
        )

    with pytest.raises(exceptions.ProgrammingError, match="takes a fraction"):
        presentation_of(Shipment)
