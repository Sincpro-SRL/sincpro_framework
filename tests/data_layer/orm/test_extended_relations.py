"""An aggregate with relations that other modules extend: an order with its lines, its customer and
its labels, the fiscal order with its withholdings, the delivered one with its stops, and the class
that consolidates them.

    customer_order ── order_fiscal     ── withholding        one id in the three tables
                   └─ order_delivery   ── delivery_stop
                   └─ order_line ── line_delivery            a line may be extended too
                                 └─ line_fiscal

Whatever class an order is read as, it is the same order: its lines, its customer and its labels
are there, and it leaves with every row and every part of it.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pytest
from sqlalchemy import Column, ForeignKey, Integer, MetaData, Table, Text, select, text
from sqlalchemy.orm import aliased, registry

from sincpro_framework import UseFramework
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.data_layer import exceptions as data_exceptions
from sincpro_framework.data_layer.orm import (
    Consolidated,
    Orphans,
    TableRelation,
    map_aggregates,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.repository import Repository
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import (
    entity_table,
)
from sincpro_framework.ddd import (
    All,
    Condition,
    Criteria,
    Edit,
    EditAction,
    Entity,
    EntityEdits,
    Get,
    Increment,
    ResponseEdit,
    ResponseRecord,
    Specification,
    Through,
)
from sincpro_framework.ddd.criteria import Grouping, GroupingLevel, Pagination, Sort

from .engines import ENGINES, fresh


@dataclass
class Customer(Entity):
    name: str = ""
    orders: "list[Order]" = field(default_factory=list)
    deliveries: "list[OrderDelivery]" = field(default_factory=list)
    whole: "list[OrderWhole]" = field(default_factory=list)


@dataclass
class Label(Entity):
    name: str = ""


@dataclass
class Line(Entity):
    order_id: str = ""
    product: str = ""


@dataclass
class LineDelivery(Line):
    carrier: str | None = None


@dataclass
class LineFiscal(Line):
    rate: int = 13


@dataclass
class Order(Entity):
    number: str = ""
    amount: int = 0
    customer_id: str | None = None
    customer: Customer | None = None
    lines: list[Line] = field(default_factory=list)
    labels: list[Label] = field(default_factory=list)


@dataclass
class Withholding(Entity):
    order_id: str = ""


@dataclass
class OrderFiscal(Order):
    code: str | None = None
    withholdings: list[Withholding] = field(default_factory=list)


@dataclass
class Stop(Entity):
    order_id: str = ""


@dataclass
class OrderDelivery(Order):
    route: str | None = None
    boxes: int = 1
    stops: list[Stop] = field(default_factory=list)


@dataclass
class OrderWhole(Entity):
    number: str = ""
    amount: int = 0
    customer_id: str | None = None
    code: str | None = None
    route: str | None = None
    boxes: int | None = None
    customer: Customer | None = None
    lines: list[Line] = field(default_factory=list)
    labels: list[Label] = field(default_factory=list)
    withholdings: list[Withholding] = field(default_factory=list)
    stops: list[Stop] = field(default_factory=list)


@dataclass
class Entry(Entity):
    """Something of another module that points at an order."""

    order_id: str = ""


class ResponseOrder(ResponseRecord):
    order: Order


class ResponseEditOrder(ResponseEdit):
    order: Order


class QueryGetOrder(Get[Order, ResponseOrder]):
    pass


class CommandEditOrder(Edit[Order, ResponseEditOrder]):
    pass


CLASSES = [Order, OrderFiscal, OrderDelivery, OrderWhole]
"""What an order may be read as."""

metadata = MetaData()
mapping = registry(metadata=metadata)
order_label = Table(
    "order_label",
    metadata,
    Column("order_id", Text, ForeignKey("customer_order.id"), primary_key=True),
    Column("label_id", Text, ForeignKey("label.id"), primary_key=True),
)


def below(name: str, parent: str, *columns: Column) -> Table:
    """The table of an extension: the key of what it extends, and its own columns."""
    key = Column("id", Text, ForeignKey(f"{parent}.id"), primary_key=True)
    return Table(name, metadata, key, *columns)


def part(name: str, parent: str) -> Table:
    return entity_table(name, metadata, Column("order_id", Text, ForeignKey(f"{parent}.id")))


map_aggregates(
    mapping,
    {
        Customer: entity_table("customer", metadata, Column("name", Text)),
        Label: entity_table("label", metadata, Column("name", Text)),
        Order: entity_table(
            "customer_order",
            metadata,
            Column("number", Text),
            Column("amount", Integer),
            Column("customer_id", Text, ForeignKey("customer.id")),
        ),
        Line: entity_table(
            "order_line",
            metadata,
            Column("order_id", Text, ForeignKey("customer_order.id")),
            Column("product", Text),
        ),
        Entry: part("entry", "customer_order"),
    },
    relations={
        Order: {
            "lines": TableRelation.foreign_key(Line, "order_id", orphans=Orphans.DELETE),
            "labels": TableRelation.many_to_many(Label, order_label, "order_id", "label_id"),
        }
    },
)
map_aggregates(
    mapping,
    {
        LineDelivery: below("line_delivery", "order_line", Column("carrier", Text)),
        LineFiscal: below("line_fiscal", "order_line", Column("rate", Integer)),
        OrderFiscal: below("order_fiscal", "customer_order", Column("code", Text)),
        Withholding: part("withholding", "order_fiscal"),
    },
    relations={
        OrderFiscal: {
            "withholdings": TableRelation.foreign_key(
                Withholding, "order_id", orphans=Orphans.DELETE
            )
        }
    },
)
map_aggregates(
    mapping,
    {
        OrderDelivery: below(
            "order_delivery",
            "customer_order",
            Column("route", Text),
            Column("boxes", Integer),
        ),
        Stop: part("delivery_stop", "order_delivery"),
    },
    relations={
        OrderDelivery: {
            "stops": TableRelation.foreign_key(Stop, "order_id", orphans=Orphans.DELETE)
        }
    },
)
map_aggregates(
    mapping,
    {OrderWhole: Consolidated(Order, OrderFiscal, OrderDelivery)},
    relations={
        Customer: {
            "orders": TableRelation.foreign_key(Order, "customer_id", owned=False),
            "deliveries": TableRelation.foreign_key(
                OrderDelivery, "customer_id", owned=False
            ),
            "whole": TableRelation.foreign_key(OrderWhole, "customer_id", owned=False),
        }
    },
)


@pytest.fixture(params=ENGINES)
def store(request) -> Repository:
    repository = Repository(fresh(request.param, metadata))
    repository.save(
        [
            Customer(id="ana", name="Ana"),
            Customer(id="beto", name="Beto"),
            Label(id="urgent", name="urgent"),
            Label(id="gift", name="gift"),
        ]
    )
    return repository


@pytest.fixture
def rows(store) -> Callable[..., dict[str, list[str]]]:
    """The identities each of these tables holds now."""

    def identities(*tables: str) -> dict[str, list[str]]:
        with store.database.engine.connect() as connection:
            return {
                table: list(
                    connection.execute(text(f"SELECT id FROM {table} ORDER BY id")).scalars()
                )
                for table in tables
            }

    return identities


def by(name: str, value: Any) -> Criteria:
    return Criteria(selection=Condition(field=name, value=value))


def held(order: Any) -> tuple[Any, ...]:
    """What an order holds of the relations every class of it has."""
    return (
        order.customer and order.customer.name,
        sorted(line.product for line in order.lines),
        sorted(label.name for label in order.labels),
    )


# ── the relations of what it extends ────────────────────────────────────────────────────────


def test_a_draft_that_gives_the_order_a_route_is_read_with_the_order_s_relations(store):
    """The route is a field of the delivered order, which this one is not yet."""
    store.save(
        Order(
            id="1", customer_id="ana", lines=[Line(id="1-pen", order_id="1", product="pen")]
        )
    )
    desk = UseFramework("orders", log_after_execution=False)
    desk.add_dependency("repository", store)
    desk.store_context_in(InMemoryContexts())

    @desk.feature([QueryGetOrder, CommandEditOrder])
    class OrderForms(EntityEdits[Order]):
        pass

    asked = Specification.model_validate({"route": {}, "customer": {}, "lines": {}})
    with desk.context({"user_id": "ana"}):
        values = {"route": "R7", "customer_id": "beto"}
        drafted = desk(CommandEditOrder(id="1", values=values), ResponseEditOrder)
        assert drafted.draft is not None
        read = desk(
            QueryGetOrder(id="1", draft=True, criteria=Criteria(specification=asked)),
            ResponseOrder,
        ).model_dump(mode="json")["order"]
        assert (read["route"], read["customer"]["name"]) == ("R7", "Beto")
        assert [line["product"] for line in read["lines"]["items"]] == ["pen"]

        desk(
            CommandEditOrder(id="1", version=drafted.draft.version, action=EditAction.SAVE),
            ResponseEditOrder,
        )
    with store.context() as unit:
        delivered = unit.get(OrderDelivery, "1")
        assert (delivered.route, held(delivered)) == ("R7", ("Beto", ["pen"], []))


@pytest.mark.parametrize("entity", CLASSES)
def test_an_order_has_its_lines_its_customer_and_its_labels_whatever_its_class(store, entity):
    store.save(
        entity(
            id="1",
            customer_id="ana",
            lines=[Line(id="1-pen", product="pen"), Line(id="1-ink", product="ink")],
            labels=[store.get(Label, "urgent")],
        )
    )

    with store.context() as unit:
        order = unit.get(entity, "1")
        assert held(order) == ("Ana", ["ink", "pen"], ["urgent"])
        order.lines = [one for one in order.lines if one.product == "pen"]
        order.lines.append(Line(id="1-cap", product="cap"))
        order.labels = [unit.get(Label, "gift")]
        unit.save(order)

    for read_as in CLASSES if entity is OrderWhole else {Order, entity}:
        with store.context() as unit:
            assert held(unit.get(read_as, "1")) == ("Ana", ["cap", "pen"], ["gift"])


def test_an_extension_may_have_parts_of_its_own_and_the_consolidated_has_them_all(store):
    store.save(OrderFiscal(id="1", withholdings=[Withholding(id="w")]))
    store.save(OrderDelivery(id="2", stops=[Stop(id="s")]))
    whole = OrderWhole(
        id="3",
        lines=[Line(id="l")],
        withholdings=[Withholding(id="w3")],
        stops=[Stop(id="s3")],
    )
    store.save(whole)

    with store.context() as unit:
        assert [
            tuple(len(parts) for parts in (one.lines, one.withholdings, one.stops))
            for one in (unit.get(OrderWhole, "1"), unit.get(OrderWhole, "2"), whole)
        ] == [(0, 1, 0), (0, 0, 1), (1, 1, 1)]


def test_a_part_of_one_module_is_saved_before_another_goes_on_with_the_order(store, rows):
    """The stops are the delivery's: the fiscal order has nowhere to hold the one just added."""
    store.save(OrderDelivery(id="1", lines=[Line(id="pen")], stops=[Stop(id="first")]))

    with store.context() as unit:
        delivery = unit.get(OrderDelivery, "1")
        delivery.stops = delivery.stops.append(Stop(id="second"))
        with pytest.raises(data_exceptions.ProgrammingError, match="stops.*save it first"):
            unit.extend(delivery, OrderFiscal)

        unit.save(delivery)
        delivery.lines = delivery.lines.append(Line(id="ink"))
        unit.save(unit.extend(delivery, OrderFiscal))

    assert rows("delivery_stop", "order_line", "order_fiscal") == {
        "delivery_stop": ["first", "second"],
        "order_line": ["ink", "pen"],
        "order_fiscal": ["1"],
    }


def test_a_line_taken_out_leaves_whole_and_the_others_stay(store, rows):
    """The order holds lines of the core and of its extensions: the one taken out leaves with the
    rows both modules have of it, and whatever the class of the others, they stay."""
    store.save(
        Order(id="1", lines=[Line(id="a"), LineDelivery(id="b"), LineDelivery(id="c")])
    )
    store.extend(store.get(Line, "b"), LineFiscal)
    assert rows("line_delivery", "line_fiscal") == {
        "line_delivery": ["b", "c"],
        "line_fiscal": ["b"],
    }

    with store.context() as unit:
        order = unit.get(Order, "1")
        order.lines = [one for one in order.lines if one.id != "b"]
        unit.save(order)

    assert rows("order_line", "line_delivery", "line_fiscal") == {
        "order_line": ["a", "c"],
        "line_delivery": ["c"],
        "line_fiscal": [],
    }


# ── an order leaves whole ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("entity", CLASSES)
def test_removing_an_order_takes_the_rows_and_the_parts_of_every_module(store, rows, entity):
    """Its two extensions do not know each other: whoever removes the order, read as whatever
    class, leaves nothing of it behind."""
    store.save(
        OrderWhole(
            id="1",
            code="A1",
            route="north",
            lines=[LineDelivery(id="l", carrier="DHL")],
            labels=[store.get(Label, "gift")],
            withholdings=[Withholding(id="w")],
            stops=[Stop(id="s")],
        )
    )

    store.remove(store.get(entity, "1"))

    tables = (
        "customer_order order_fiscal order_delivery order_line line_delivery withholding "
        "delivery_stop"
    ).split()
    assert rows(*tables) == dict.fromkeys(tables, [])
    assert store.count(Label).value == 2


# ── the class of each row ───────────────────────────────────────────────────────────────────


def test_each_line_is_of_its_own_class_however_it_is_read(store):
    """An order holds a plain line and one with a delivery: read through the order, a page of
    them, the first of each group or a statement of the project's, each one is what it is."""
    store.save(
        Order(
            id="1",
            lines=[
                Line(id="a", product="pen"),
                LineDelivery(id="b", product="ink", carrier="DHL"),
            ],
        )
    )
    by_product = Grouping(group_by=(GroupingLevel(field="product"),))
    a_page = Specification({"lines": Criteria(pagination=Pagination(limit=5))})
    other = aliased(Line)

    with store.context() as unit:
        readings = [
            list(unit.search(Line)),
            list(unit.search(Line, Criteria(grouping=by_product))),
            list(unit.search(Order, Criteria(specification=a_page)).items[0].lines),
            list(unit.session.scalars(select(other).order_by(other.id))),
        ]
    with store.context() as unit:
        readings.append(list(unit.get(Order, "1").lines))

    for lines in readings:
        assert {one.id: type(one) for one in lines} == {"a": Line, "b": LineDelivery}
        assert [one.carrier for one in lines if isinstance(one, LineDelivery)] == ["DHL"]


def test_the_first_of_each_group_ordered_by_a_field_an_extension_adds(store):
    store.save(
        [
            OrderDelivery(id="1", number="A", route="south"),
            OrderDelivery(id="2", number="A", route="north"),
            Order(id="3", number="A"),
        ]
    )

    [group] = store.group_by_levels(
        Order,
        Criteria(
            grouping=Grouping(group_by=(GroupingLevel(field="number"),)),
            order=Sort.parse("route"),
            pagination=Pagination(limit=5),
        ),
    )

    assert group.ids == ["3", "2", "1"]


# ── filters and groups that cross to an extended class ──────────────────────────────────────


@pytest.fixture
def delivered(store) -> Repository:
    """Ana has a plain order and one delivered; Beto, two delivered."""
    store.save(
        [
            Order(id="1", number="1", customer_id="ana"),
            OrderDelivery(id="2", number="2", customer_id="ana", route="north"),
            OrderDelivery(id="3", number="3", customer_id="beto", route="south"),
            OrderDelivery(id="4", number="4", customer_id="beto", route="north"),
        ]
    )
    return store


@pytest.mark.parametrize(
    "through, values, expected",
    [
        ("deliveries", {"number": "2"}, ["ana"]),
        ("deliveries", {"number": "1"}, []),
        ("deliveries", {"route": "north"}, ["ana", "beto"]),
        ("deliveries", {"number": "3", "route": "south"}, ["beto"]),
        ("deliveries", {"number": "3", "route": "north"}, []),
        ("orders", {"route": "south"}, ["beto"]),
        ("whole", {"number": "1"}, ["ana"]),
        ("whole", {"number": "4", "route": "north"}, ["beto"]),
        ("whole", {"number": "3", "route": "north"}, []),
    ],
)
def test_a_filter_crosses_to_a_class_stored_in_several_tables(
    delivered, through, values, expected
):
    """An order is one record in two tables: both conditions are about the same one, and an order
    that is not delivered is none of the deliveries."""
    selection = All(
        all=[Condition(field=name, value=value) for name, value in values.items()]
    )

    found = delivered.search(
        Customer, Criteria(selection=Through(through=through, selection=selection))
    )

    assert sorted(one.id for one in found) == expected


# ── what points at what, in one call ────────────────────────────────────────────────────────


@pytest.mark.parametrize("entity", CLASSES)
def test_what_points_at_an_order_is_stored_after_it_and_removed_before(store, rows, entity):
    entry, order = Entry(id="e", order_id="1"), entity(id="1")

    store.save([entry, order])
    assert rows("entry", "customer_order") == {"entry": ["e"], "customer_order": ["1"]}

    store.remove([order, entry])
    assert rows("entry", "customer_order") == {"entry": [], "customer_order": []}


# ── writes by criteria ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("entity", [OrderDelivery, OrderWhole])
def test_update_all_sets_the_fields_of_every_table(delivered, entity):
    """The filter names a field the write changes: every order it matched is written, in both of
    its tables, and once."""
    changed = delivered.update_all(
        entity, by("route", "north"), {"amount": 7, "route": "west", "boxes": Increment(2)}
    )

    assert changed == 2
    found = {one.id: one for one in delivered.search(OrderDelivery)}
    assert {
        one.id: (one.amount, one.route, one.boxes, one.version) for one in found.values()
    } == {"2": (7, "west", 3, 2), "3": (0, "south", 1, 1), "4": (7, "west", 3, 2)}


def test_update_all_of_a_consolidated_class_gives_the_rows_an_extension_lacks(delivered):
    changed = delivered.update_all(OrderWhole, by("number", "1"), {"route": "east"})

    assert changed == 1
    order = delivered.get(Order, "1")
    assert isinstance(order, OrderDelivery) and (order.route, order.boxes) == ("east", 1)


def test_the_records_in_hand_say_what_a_write_by_criteria_set(delivered):
    with delivered.context() as unit:
        order = unit.get(OrderDelivery, "2")

        unit.update_all(OrderDelivery, by("number", "2"), {"amount": 9, "route": "east"})

        assert (order.amount, order.route, order.version) == (9, "east", 2)


@pytest.mark.parametrize("entity", CLASSES)
def test_remove_all_takes_every_row_of_the_orders_it_matches(delivered, rows, entity):
    """By the core, which does not know who extends it, or by one of its extensions."""
    delivered.save(OrderFiscal(id="5", number="5", code="A1"))
    number = "5" if entity is OrderFiscal else "2"

    assert delivered.remove_all(entity, by("number", number)) == 1

    left = {"2", "3", "4", "5"} - {number}
    assert rows("customer_order", "order_delivery", "order_fiscal") == {
        "customer_order": ["1", *sorted(left)],
        "order_delivery": sorted(left - {"5"}),
        "order_fiscal": sorted(left & {"5"}),
    }


def test_a_record_in_hand_that_a_write_by_criteria_removed_is_not_answered_again(delivered):
    with delivered.context() as unit:
        assert unit.get(OrderDelivery, "2") is not None

        unit.remove_all(OrderDelivery, by("number", "2"))

        assert unit.get(OrderDelivery, "2") is None
        assert unit.get(Order, "2") is None


@pytest.mark.parametrize("entity", [OrderDelivery, OrderWhole])
def test_one_insert_cannot_upsert_a_record_of_several_tables(store, entity):
    with pytest.raises(
        data_exceptions.ProgrammingError, match="fields are in several tables"
    ):
        store.upsert(entity(id="1", route="north"), on=("id",))
