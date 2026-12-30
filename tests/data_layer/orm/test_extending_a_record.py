"""A stored order taken as the class of a module that extends it: `extend` answers it as that class,
given the rows it lacks, and it is still the one order whatever the other modules do with it.

    customer_order ── order_delivery(route)     each module's columns in a table of its own
                   └─ order_fiscal(code)
    customer_order(…, route, code)              or in the order's own table, its type stored or not
"""

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import Column, ForeignKey, MetaData, Table, Text, event
from sqlalchemy.orm import registry

from sincpro_framework import UseFramework
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.data_layer import exceptions as data_exceptions
from sincpro_framework.data_layer.orm import (
    Consolidated,
    Orphans,
    Repository,
    TableRelation,
    map_aggregates,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import (
    entity_table,
)
from sincpro_framework.ddd import (
    Condition,
    Criteria,
    Edit,
    EditAction,
    Entity,
    EntityEdits,
    ResponseEdit,
    Specification,
)
from sincpro_framework.ddd.criteria import Grouping, GroupingLevel
from sincpro_framework.ddd.repositories.data_filters import DataFilter, DataFilters

from .engines import ENGINES, fresh

LAYOUTS = ["own_tables", "own_tables_typed", "core_table", "core_table_typed"]
"""Where the columns of the modules are, and whether the core stores the type of its rows."""


def mapped(layout: str) -> SimpleNamespace:
    """The order and what extends it, mapped the way `layout` says."""

    @dataclass
    class Line(Entity):
        order_id: str = ""
        product: str = ""

    @dataclass
    class Order(Entity):
        number: str = ""
        lines: list[Line] = field(default_factory=list)

    @dataclass
    class OrderDelivery(Order):
        route: str | None = None

    @dataclass
    class OrderFiscal(Order):
        code: str | None = None

    @dataclass
    class OrderWhole(Entity):
        number: str = ""
        route: str | None = None
        code: str | None = None
        lines: list[Line] = field(default_factory=list)

    @dataclass
    class Invoice(Entity):
        number: str = ""

    metadata = MetaData()
    mapping = registry(metadata=metadata)
    in_core = layout.startswith("core_table")
    columns = [Column("number", Text)]
    columns += [Column("route", Text), Column("code", Text)] if in_core else []
    columns += [Column("extension_type", Text)] if layout.endswith("typed") else []
    order = entity_table("customer_order", metadata, *columns)
    map_aggregates(
        mapping,
        {
            Order: order,
            Line: entity_table(
                "order_line",
                metadata,
                Column("order_id", Text, ForeignKey("customer_order.id")),
                Column("product", Text),
            ),
            Invoice: entity_table("invoice", metadata, Column("number", Text)),
        },
        relations={
            Order: {
                "lines": TableRelation.foreign_key(Line, "order_id", orphans=Orphans.DELETE)
            }
        },
    )

    def table(name: str, column: str) -> Table:
        if in_core:
            return order
        key = Column("id", Text, ForeignKey("customer_order.id"), primary_key=True)
        return Table(name, metadata, key, Column(column, Text))

    map_aggregates(mapping, {OrderDelivery: table("order_delivery", "route")})
    map_aggregates(mapping, {OrderFiscal: table("order_fiscal", "code")})
    if not in_core:
        whole = Consolidated(Order, OrderDelivery, OrderFiscal)
        map_aggregates(mapping, {OrderWhole: whole})
    return SimpleNamespace(
        metadata=metadata,
        Line=Line,
        Order=Order,
        OrderDelivery=OrderDelivery,
        OrderFiscal=OrderFiscal,
        OrderWhole=OrderWhole,
        Invoice=Invoice,
    )


def stored_in(layout: str, engine_url: str) -> SimpleNamespace:
    """The classes of a layout and a store holding order "1", with two lines, of no module yet."""
    world = mapped(layout)
    world.store = Repository(fresh(engine_url, world.metadata))
    lines = [world.Line(id="desk", product="desk"), world.Line(id="lamp", product="lamp")]
    world.store.save(world.Order(id="1", number="N1", lines=lines))
    return world


@pytest.fixture(params=ENGINES)
def engine_url(request) -> str:
    return request.param


@pytest.fixture(params=LAYOUTS)
def order_of(request, engine_url) -> SimpleNamespace:
    """The order in every layout."""
    return stored_in(request.param, engine_url)


@pytest.fixture
def in_tables(engine_url) -> SimpleNamespace:
    """The order with each module's columns in a table of its own."""
    return stored_in("own_tables", engine_url)


def of_both_modules(world: SimpleNamespace) -> None:
    """Order "1" delivered on route "north" and invoiced under code "A1", in one unit of work."""
    with world.store.context() as unit:
        delivery = unit.extend(unit.get(world.Order, "1"), world.OrderDelivery)
        delivery.route = "north"
        unit.save(delivery)
        fiscal = unit.extend(delivery, world.OrderFiscal)
        fiscal.code = "A1"
        unit.save(fiscal)


# ── one record, whatever the modules that extend it ─────────────────────────────────────────


def test_two_modules_work_on_one_record_in_one_unit_of_work(order_of):
    of_both_modules(order_of)

    delivery = order_of.store.get(order_of.OrderDelivery, "1")
    fiscal = order_of.store.get(order_of.OrderFiscal, "1")
    assert (delivery.number, delivery.route) == ("N1", "north")
    assert (fiscal.number, fiscal.code) == ("N1", "A1")
    assert order_of.store.count(order_of.Order).value == 1


def test_each_module_reads_counts_groups_and_writes_a_record_the_two_extend(order_of):
    of_both_modules(order_of)
    store = order_of.store

    for entity, name, value in (
        (order_of.OrderDelivery, "route", "north"),
        (order_of.OrderFiscal, "code", "A1"),
    ):
        its_own = Criteria(selection=Condition(field=name, value=value))
        assert [type(one) for one in store.search(entity, its_own)] == [entity]
        assert store.count(entity, its_own).value == 1
        assert store.first(entity, its_own).id == "1"
        by_value = Criteria(grouping=Grouping(group_by=(GroupingLevel(field=name),)))
        assert [
            (one.value, one.count) for one in store.group_by_levels(entity, by_value)
        ] == [(value, 1)]
        assert store.update_all(entity, its_own, {name: f"{value}-2"}) == 1
        assert getattr(store.get(entity, "1"), name) == f"{value}-2"


def test_the_form_of_the_core_gives_a_field_of_one_module_to_a_record_of_another(order_of):
    store, Order = order_of.store, order_of.Order
    delivery = store.extend(store.get(Order, "1"), order_of.OrderDelivery)
    delivery.route = "north"
    store.save(delivery)

    class ResponseOrder(ResponseEdit):
        order: Order

    class CommandEditOrder(Edit[Order, ResponseOrder]):
        pass

    orders = UseFramework("orders", log_after_execution=False)
    orders.add_dependency("repository", store)
    orders.store_context_in(InMemoryContexts())

    @orders.feature(CommandEditOrder)
    class OrderForms(EntityEdits[Order]):
        pass

    save = CommandEditOrder(id="1", values={"code": "A1"}, action=EditAction.SAVE)
    assert orders(save, ResponseOrder).order.code == "A1"

    assert store.get(order_of.OrderDelivery, "1").route == "north"
    assert store.get(order_of.OrderFiscal, "1").code == "A1"


def test_an_order_of_no_module_is_of_none(order_of):
    store = order_of.store

    assert type(store.get(order_of.Order, "1")) is order_of.Order
    for entity in (order_of.OrderDelivery, order_of.OrderFiscal):
        assert store.get(entity, "1") is None
        assert store.search(entity, Criteria()).items == ()
        assert store.count(entity).value == 0


# ── one object per record in a unit of work ─────────────────────────────────────────────────


def test_a_record_in_hand_as_a_module_s_class_says_how_another_module_goes_on(in_tables):
    of_both_modules(in_tables)
    Delivery, Fiscal = in_tables.OrderDelivery, in_tables.OrderFiscal
    its_own = Criteria(selection=Condition(field="id", value="1"))
    how = r"extend\(record, OrderFiscal\)"

    with in_tables.store.context() as unit:
        delivery = unit.get(Delivery, "1")
        for read in (
            lambda: unit.get(Fiscal, "1"),
            lambda: unit.browse(Fiscal, ["1"]),
            lambda: unit.search(Fiscal, its_own),
            lambda: unit.first(Fiscal, its_own),
            lambda: unit.fetch_all(Fiscal, its_own),
        ):
            with pytest.raises(data_exceptions.ProgrammingError, match=how):
                read()

        assert unit.extend(delivery, Fiscal).code == "A1"
        assert unit.get(Fiscal, "1").code == "A1"


def test_a_consolidated_class_reads_a_record_in_hand_as_a_module_s_class(in_tables):
    of_both_modules(in_tables)

    with in_tables.store.context() as unit:
        unit.get(in_tables.OrderDelivery, "1")
        whole = unit.get(in_tables.OrderWhole, "1")

        assert (whole.route, whole.code) == ("north", "A1")


def test_the_record_handed_to_a_save_is_the_one_written(in_tables):
    """Read before the block, and read again inside it by somebody else: one of the two objects
    stands for the record, and it is the one the save was given."""
    store, Order = in_tables.store, in_tables.Order
    outside = store.get(Order, "1")
    outside.number = "N2"

    with store.context() as unit:
        read_inside = unit.get(Order, "1")
        unit.save(outside)

    assert (read_inside.number, store.get(Order, "1").number) == ("N1", "N2")


def test_a_change_nobody_saved_is_never_let_go_of_for_another_object(in_tables):
    store, Order = in_tables.store, in_tables.Order
    outside = store.get(Order, "1")

    with store.context() as unit:
        unit.get(Order, "1").number = "N2"
        with pytest.raises(
            data_exceptions.ProgrammingError, match="change and save that one"
        ):
            unit.save(outside)


# ── what the record held goes with it ───────────────────────────────────────────────────────


def test_the_relations_it_read_and_what_it_changed_go_with_it(order_of):
    """The lines are read once, the one taken out and the new number are saved with the module's
    own field, by the one save."""
    store = order_of.store
    with store.context() as unit:
        order = unit.get(order_of.Order, "1")
        order.number = "N2"
        order.lines = [one for one in order.lines if one.id == "desk"]

        asked: list[str] = []
        engine = store.database.engine
        listener = lambda *arguments: asked.append(arguments[2])  # noqa: E731
        event.listen(engine, "before_cursor_execute", listener)
        delivery = unit.extend(order, order_of.OrderDelivery)
        assert (delivery.number, [one.id for one in delivery.lines]) == ("N2", ["desk"])
        event.remove(engine, "before_cursor_execute", listener)
        assert not [one for one in asked if "FROM order_line" in one]

        delivery.route = "north"
        unit.save(delivery)

    read = Criteria(specification=Specification({"lines": Criteria()}))
    stored = store.get(order_of.Order, "1", detail=read)
    assert (stored.number, stored.route) == ("N2", "north")
    assert [one.id for one in stored.lines] == ["desk"]


def test_extending_saves_nothing_that_was_changed(order_of):
    store = order_of.store
    order = store.get(order_of.Order, "1")
    order.number = "N2"

    delivery = store.extend(order, order_of.OrderDelivery)

    assert delivery.number == "N2"
    assert store.get(order_of.Order, "1").number == "N1"
    delivery.route = "north"
    store.save(delivery)
    assert store.get(order_of.OrderDelivery, "1").number == "N2"


def test_a_field_the_other_module_does_not_have_is_saved_first(in_tables):
    with in_tables.store.context() as unit:
        delivery = unit.extend(unit.get(in_tables.Order, "1"), in_tables.OrderDelivery)
        delivery.route = "north"

        with pytest.raises(data_exceptions.ProgrammingError, match="route.*save it first"):
            unit.extend(delivery, in_tables.OrderFiscal)


# ── a filter over what is extended ──────────────────────────────────────────────────────────


class OnlyWhere(DataFilter):
    """Of the records of one class, those that hold a value."""

    def __init__(self, entity: type, field: str, value: str) -> None:
        self.entity = entity
        self.condition = Condition(field=field, value=value)

    def criteria(self, aggregate: type) -> Criteria | None:
        return Criteria(selection=self.condition) if aggregate is self.entity else None


def test_an_order_is_extended_under_a_filter_it_answers_once_it_is_saved(order_of):
    store, OrderDelivery = order_of.store, order_of.OrderDelivery

    in_the_north = OnlyWhere(OrderDelivery, "route", "north")
    with DataFilters.applied(in_the_north), store.context() as unit:
        delivery = unit.extend(unit.get(order_of.Order, "1"), OrderDelivery)
        delivery.route = "north"
        unit.save(delivery)

    stored = store.get(OrderDelivery, "1")
    assert (stored.number, stored.route) == ("N1", "north")


def test_a_delivery_a_filter_leaves_out_is_not_taken_as_one_from_another_class(order_of):
    of_both_modules(order_of)
    store, OrderDelivery = order_of.store, order_of.OrderDelivery
    fiscal = store.get(order_of.OrderFiscal, "1")

    with DataFilters.applied(OnlyWhere(OrderDelivery, "route", "south")):
        with pytest.raises(data_exceptions.ProgrammingError, match="outside the data filter"):
            store.extend(fiscal, OrderDelivery)

    with DataFilters.applied(OnlyWhere(OrderDelivery, "route", "north")):
        assert store.extend(fiscal, OrderDelivery).route == "north"


def test_an_order_is_not_extended_by_a_change_that_makes_it_answer_the_filter(order_of):
    store, Order = order_of.store, order_of.Order
    order = store.get(Order, "1")
    order.number = "N2"

    with DataFilters.applied(OnlyWhere(Order, "number", "N2")):
        with pytest.raises(data_exceptions.StaleAggregate):
            store.extend(order, order_of.OrderDelivery)

    assert type(store.get(Order, "1")) is Order


# ── what is refused, or undone, leaves nothing ──────────────────────────────────────────────


def test_a_savepoint_undone_leaves_the_record_as_it_was(in_tables):
    store = in_tables.store
    with store.context() as unit:
        order = unit.get(in_tables.Order, "1")
        with pytest.raises(RuntimeError), unit.savepoint():
            unit.extend(order, in_tables.OrderDelivery)
            raise RuntimeError("the carrier did not answer")

        assert type(unit.get(in_tables.Order, "1")) is in_tables.Order

    assert store.get(in_tables.OrderDelivery, "1") is None


def test_a_record_saved_or_removed_since_it_was_read_is_not_extended(in_tables):
    store, Order = in_tables.store, in_tables.Order
    first, second, third = (store.get(Order, "1") for _ in range(3))
    second.number = "N2"
    store.save(second)

    with pytest.raises(data_exceptions.StaleAggregate, match="version 1, stored 2"):
        store.extend(first, in_tables.OrderDelivery)
    assert store.get(in_tables.OrderDelivery, "1") is None

    store.remove(store.get(Order, "1"))
    with pytest.raises(data_exceptions.StaleAggregate, match="stored None"):
        store.extend(third, in_tables.OrderDelivery)


@pytest.mark.parametrize("wanted", ["OrderWhole", "Invoice"])
def test_a_class_that_does_not_extend_the_record_is_refused(in_tables, wanted):
    order: Any = in_tables.store.get(in_tables.Order, "1")

    with pytest.raises(data_exceptions.ProgrammingError, match="not mapped as an extension"):
        in_tables.store.extend(order, getattr(in_tables, wanted))
