"""The forms of an entity no table was mapped for, over a store in memory: its lines and its customer
are plain fields of the class, and a form reads, shows and saves them as it does over a database.
"""

from dataclasses import dataclass, field

import pytest

from sincpro_framework import BoundedContext
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Criteria,
    Edit,
    EditAction,
    Entity,
    EntityEdits,
    Get,
    PreviewEntity,
    ResponseEdit,
    ResponsePreviewEntity,
    ResponseRecord,
    Specification,
    compute,
)


@dataclass(kw_only=True)
class Step:
    """A value of the order, with no identity of its own."""

    name: str = ""


@dataclass(kw_only=True)
class Customer(Entity):
    name: str = ""


@dataclass(kw_only=True)
class Tax(Entity):
    rate: int = 0


@dataclass(kw_only=True)
class Line(Entity):
    quantity: int = 1
    rates: int = 0
    taxes: list[Tax] = field(default_factory=list)

    @compute(lambda line: line.rates, depends=lambda line: (line.taxes,))
    def rates_of(self) -> int:
        return sum(tax.rate for tax in self.taxes)


@dataclass(kw_only=True)
class Order(Entity):
    number: str = ""
    steps: list[Step] = field(default_factory=list)
    customer: Customer | None = None
    lines: list[Line] = field(default_factory=list)


class ResponseOrder(ResponseRecord):
    order: Order


class ResponseEditOrder(ResponseEdit):
    order: Order


class QueryGetOrder(Get[Order, ResponseOrder]):
    pass


class QueryPreviewOrder(PreviewEntity[Order, ResponsePreviewEntity]):
    pass


class CommandEditOrder(Edit[Order, ResponseEditOrder]):
    pass


@pytest.fixture
def store() -> MemoryRepository:
    taxes = [Tax(id="t1", rate=13), Tax(id="t2", rate=3)]
    lines = [Line(id="l1", taxes=taxes), Line(id="l2", quantity=2)]
    ana = Customer(id="ana", name="Ana")
    steps = [Step(name="cut"), Step(name="glue")]
    return MemoryRepository(
        Order(id="o1", number="N1", steps=steps, customer=ana, lines=lines)
    )


@pytest.fixture
def desk(store: MemoryRepository):
    desk = BoundedContext("plain", log_after_execution=False)
    desk.add_dependency("repository", store)
    desk.store_context_in(InMemoryContexts())

    @desk.feature([QueryGetOrder, QueryPreviewOrder, CommandEditOrder])
    class OrderForms(EntityEdits[Order]):
        pass

    with desk.context({"user_id": "ana"}):
        yield desk


def stored_rates(store: MemoryRepository) -> dict[str, list[int]]:
    """The rates of the taxes stored of each line of order `o1`."""
    order = store.get(Order, "o1")
    assert order is not None
    return {line.id: [tax.rate for tax in line.taxes] for line in order.lines}


def test_a_get_tells_the_relations_it_names(desk):
    named = Specification.model_validate({"steps": {}, "customer": {}, "lines": {}})
    written = desk(
        QueryGetOrder(id="o1", criteria=Criteria(specification=named)), ResponseOrder
    ).model_dump(mode="json")["order"]

    assert written["steps"] == [{"name": "cut"}, {"name": "glue"}]
    assert written["customer"]["name"] == "Ana"
    assert [line["id"] for line in written["lines"]["items"]] == ["l1", "l2"]
    assert written["lines"]["count"] == {"value": 2, "exact": True}


def test_a_form_of_the_number_leaves_every_line_and_its_taxes(store: MemoryRepository, desk):
    drafted = desk(
        CommandEditOrder(id="o1", values={"number": "N2"}, changed=["number"]),
        ResponseEditOrder,
    )
    desk(
        CommandEditOrder(id="o1", version=drafted.draft.version, action=EditAction.SAVE),
        ResponseEditOrder,
    )

    stored = store.get(Order, "o1")
    assert stored is not None and stored.number == "N2"
    assert stored_rates(store) == {"l1": [13, 3], "l2": []}


def test_a_line_is_computed_over_the_taxes_the_form_did_not_send(desk):
    lines = [{"id": "l1", "quantity": 4}, {"id": "l2"}]
    previewed = desk(
        QueryPreviewOrder(id="o1", values={"lines": lines}, changed=["lines"]),
        ResponsePreviewEntity,
    )
    assert [line["rates"] for line in previewed.values["lines"]] == [16, 0]


def test_what_a_draft_takes_out_is_out_when_it_is_saved(store: MemoryRepository, desk):
    lines = [{"id": "l1", "taxes": []}]
    drafted = desk(
        CommandEditOrder(id="o1", values={"lines": lines}, changed=["lines"]),
        ResponseEditOrder,
    )
    read = desk(QueryGetOrder(id="o1", draft=True), ResponseOrder).order
    assert [(line.id, line.taxes) for line in read.lines] == [("l1", [])]
    assert stored_rates(store) == {"l1": [13, 3], "l2": []}

    desk(
        CommandEditOrder(id="o1", version=drafted.draft.version, action=EditAction.SAVE),
        ResponseEditOrder,
    )
    assert stored_rates(store) == {"l1": []}


def test_the_customer_a_form_sends_back_is_never_edited(store: MemoryRepository, desk):
    values = {"number": "N2", "customer": {"id": "ana", "name": "written by the form"}}
    desk(CommandEditOrder(id="o1", values=values, action=EditAction.SAVE), ResponseEditOrder)

    stored = store.get(Order, "o1")
    assert stored is not None and stored.customer is not None
    assert (stored.number, stored.customer.name) == ("N2", "Ana")
