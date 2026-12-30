"""The rules of a record inside a record inside another run at every door — a save, a form, an
import, a search for the broken ones —, though neither the line nor the order declares one.

    Order(number) ── lines(product) ── taxes(base, rate, amount)
                     nothing           amount = base × rate; a rate is at most 100
"""

import json
from dataclasses import dataclass, field

import pytest
from sqlalchemy import Column, ForeignKey, Integer, Text
from sqlalchemy.orm import registry

from sincpro_framework import UseFramework
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.data_layer.orm import (
    Orphans,
    Repository,
    TableRelation,
    map_aggregates,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Edit,
    EditAction,
    Entity,
    EntityEdits,
    EntityImports,
    Import,
    ImportFormat,
    PreviewEntity,
    ResponseEdit,
    ResponseImport,
    ResponsePreviewEntity,
    Specification,
    apply_values,
    check,
    compute,
)
from sincpro_framework.ddd import exceptions as ddd_exceptions
from sincpro_framework.ddd import violations_of

from .engines import ENGINES, fresh


@dataclass(kw_only=True)
class Tax(Entity):
    line_id: str | None = None
    base: int = 0
    rate: int = 0
    amount: int = 0

    @compute(lambda tax: tax.amount, depends=lambda tax: (tax.base, tax.rate))
    def amount_of(self) -> int:
        return self.base * self.rate // 100

    @check(lambda tax: (tax.rate,))
    def within_a_hundred(self) -> None:
        if self.rate > 100:
            raise ddd_exceptions.InvalidValue("A rate is at most 100")


@dataclass(kw_only=True)
class Line(Entity):
    order_id: str | None = None
    product: str = ""
    taxes: list[Tax] = field(default_factory=list)


@dataclass(kw_only=True)
class Order(Entity):
    number: str = ""
    lines: list[Line] = field(default_factory=list)

    @classmethod
    def DEFAULT_GET_ID(cls) -> str:
        return "number"

    @classmethod
    def DEFAULT_READING(cls) -> Specification:
        return Specification.model_validate({"lines": {"specification": {"taxes": {}}}})


@dataclass(kw_only=True)
class Book(Entity):
    shelf_id: str | None = None
    title: str = ""


@dataclass(kw_only=True)
class Shelf(Entity):
    books: list[Book] = field(default_factory=list)

    @check(lambda shelf: (shelf.books,))
    def at_most_fifty(self) -> None:
        if len(self.books) > 50:
            raise ddd_exceptions.InvalidValue(f"{len(self.books)} books do not fit")


records = registry()
map_aggregates(
    records,
    {
        Order: entity_table(
            "deep_order", records.metadata, Column("number", Text, unique=True)
        ),
        Line: entity_table(
            "deep_line",
            records.metadata,
            Column("order_id", Text, ForeignKey("deep_order.id")),
            Column("product", Text),
        ),
        Tax: entity_table(
            "deep_tax",
            records.metadata,
            Column("line_id", Text, ForeignKey("deep_line.id")),
            Column("base", Integer),
            Column("rate", Integer),
            Column("amount", Integer),
        ),
        Shelf: entity_table("deep_shelf", records.metadata),
        Book: entity_table(
            "deep_book",
            records.metadata,
            Column("shelf_id", Text, ForeignKey("deep_shelf.id")),
            Column("title", Text),
        ),
    },
    relations={
        Order: {"lines": TableRelation.foreign_key(Line, "order_id", orphans=Orphans.DELETE)},
        Line: {"taxes": TableRelation.foreign_key(Tax, "line_id", orphans=Orphans.DELETE)},
        Shelf: {"books": TableRelation.foreign_key(Book, "shelf_id", orphans=Orphans.DELETE)},
    },
)


class ResponseEditOrder(ResponseEdit):
    order: Order


class CommandEditOrder(Edit[Order, ResponseEditOrder]):
    pass


class QueryPreviewOrder(PreviewEntity[Order, ResponsePreviewEntity]):
    pass


class CommandImportOrders(Import[Order, ResponseImport]):
    pass


type Store = MemoryRepository | Repository


def an_order(rate: int = 13) -> Order:
    tax = Tax(id="t1", line_id="l1", base=200, rate=rate)
    return Order(id="o1", number="N1", lines=[Line(id="l1", order_id="o1", taxes=[tax])])


@pytest.fixture(params=[*ENGINES, pytest.param(None, id="memory")])
def store(request):
    if request.param is None:
        yield MemoryRepository()
        return
    database = fresh(request.param, records.metadata)
    yield Repository(database)
    database.engine.dispose()


@pytest.fixture
def desk(store: Store):
    store.save(an_order())
    desk = UseFramework("deep", log_after_execution=False)
    desk.add_dependency("repository", store)
    desk.store_context_in(InMemoryContexts())

    @desk.feature([CommandEditOrder, QueryPreviewOrder])
    class OrderForms(EntityEdits[Order]):
        pass

    @desk.feature(CommandImportOrders)
    class OrderImports(EntityImports[Order]):
        pass

    with desk.context({"user_id": "ana"}):
        yield desk


def stored_tax(store: Store) -> tuple[int, int]:
    """The rate and the amount stored of the one tax of order `o1`."""
    with store.context() as repository:
        order = repository.get(Order, "o1")
        assert order is not None
        [tax] = order.lines[0].taxes
        return tax.rate, tax.amount


def test_a_save_computes_and_judges_the_records_two_levels_down(store: Store):
    store.save(an_order())
    assert stored_tax(store) == (13, 26)

    refused = an_order(rate=1300)
    refused.id = refused.lines[0].order_id = "o2"
    with pytest.raises(ddd_exceptions.ChecksFailed) as failed:
        store.save(refused)
    assert [(one.path, one.rule) for one in failed.value.failures] == [
        (("lines", "l1", "taxes", "t1", "rate"), "Tax.within_a_hundred")
    ]


def test_a_form_computes_and_warns_of_the_records_two_levels_down(store: Store, desk):
    taxes = [{"id": "t1", "rate": 50}, {"base": 10, "rate": 1300}]
    previewed = desk(
        QueryPreviewOrder(
            id="N1", values={"lines": [{"id": "l1", "taxes": taxes}]}, changed=["lines"]
        ),
        ResponsePreviewEntity,
    )

    [line] = previewed.values["lines"]
    assert [tax["amount"] for tax in line["taxes"]] == [100, 130]
    [warned] = previewed.warnings
    assert (warned.path[0], warned.path[1], warned.path[-1]) == ("lines", "l1", "rate")
    assert stored_tax(store) == (13, 26)


def test_a_change_of_a_tax_alone_is_a_change_of_the_lines(store: Store, desk):
    values = {"lines": [{"id": "l1", "taxes": [{"id": "t1", "rate": 5}]}]}
    with store.context() as repository:
        order = repository.get(Order, "o1")
        assert apply_values(order, values) == ("lines",)
        assert apply_values(order, values) == ()
        repository.save(order)
    assert stored_tax(store) == (5, 10)

    values["lines"][0]["taxes"][0]["rate"] = 7
    desk(
        CommandEditOrder(id="N1", values=values, changed=["lines"], action=EditAction.SAVE),
        ResponseEditOrder,
    )
    assert stored_tax(store) == (7, 14)


def test_an_import_that_changes_a_tax_alone_writes_it(store: Store, desk):
    def imported(rate: int) -> ResponseImport:
        row = {"number": "N1", "lines": [{"id": "l1", "taxes": [{"id": "t1", "rate": rate}]}]}
        content = json.dumps(row).encode()
        return desk(
            CommandImportOrders(content=content, format=ImportFormat.JSON_LINES),
            ResponseImport,
        )

    assert (imported(5).updated, stored_tax(store)) == (1, (5, 10))
    again = imported(5)
    assert (again.updated, again.unchanged) == (0, 1)


def test_a_broken_rule_is_found_over_every_record_it_watches(store: Store):
    """The shelf of sixty books was judged over the first forty of them."""
    full = Shelf(books=[Book(title=str(number)) for number in range(60)])
    with UseFramework("library", log_after_execution=False).context(
        {"skip_checks": "shelves of the old library"}
    ):
        store.save([full, Shelf(books=[Book(title="alone")])])

    [found] = violations_of(store, Shelf, Shelf.at_most_fifty)
    assert (found.record_id, found.message) == (full.id, "60 books do not fit")
