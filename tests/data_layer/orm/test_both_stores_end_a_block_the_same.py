"""A unit of work ends the same over records in memory as over a database: what it saved is there,
what it changed and never saved is not — and the log names it —, and one that raises leaves nothing.

What `test_both_stores_write_the_same.py` asks of a write, asked of the block around it. First each
case by its name; then blocks nobody wrote, from a fixed seed — a run that fails, fails again.
"""

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pytest
from sqlalchemy import Column, ForeignKey, Integer, Text, delete
from sqlalchemy.orm import registry

from sincpro_framework.data_layer.orm import (
    Orphans,
    Repository,
    TableRelation,
    TypedJson,
    map_aggregates,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.data_layer.orm.sqlalchemy.services.workflows import unit_of_work
from sincpro_framework.data_layer.repositories import MemoryRepository, memory_unit
from sincpro_framework.ddd import Entity
from sincpro_framework.ddd.criteria import Condition, Criteria
from sincpro_framework.ddd.events import ChangeTrackingMixin
from sincpro_framework.ddd.repositories import Hook, Hooks

from .engines import ENGINES, fresh


@dataclass(kw_only=True)
class Customer(Entity):
    name: str = ""


@dataclass(kw_only=True)
class Line(Entity):
    order_id: str | None = None
    product: str = ""
    quantity: int = 1


@dataclass(kw_only=True)
class Order(ChangeTrackingMixin, Entity):
    number: str = ""
    tags: list[str] = field(default_factory=list)
    customer_id: str | None = None
    customer: Customer | None = None
    lines: list[Line] = field(default_factory=list)


sales = registry()
map_aggregates(
    sales,
    {
        Customer: entity_table("block_customer", sales.metadata, Column("name", Text)),
        Order: entity_table(
            "block_order",
            sales.metadata,
            Column("number", Text),
            Column("tags", TypedJson(list[str])),
            Column("customer_id", Text, ForeignKey("block_customer.id")),
        ),
        Line: entity_table(
            "block_line",
            sales.metadata,
            Column("order_id", Text, ForeignKey("block_order.id")),
            Column("product", Text),
            Column("quantity", Integer),
        ),
    },
    relations={
        Order: {"lines": TableRelation.foreign_key(Line, "order_id", orphans=Orphans.DELETE)}
    },
)

hooks = Hooks(package=None)


@hooks.on(Order)
class RefusesOne(Hook[Order]):
    """Changes the order numbered "refused", and then refuses it: a rule found broken late."""

    def before_save(self, order: Order) -> None:
        if order.number == "refused":
            order.tags.append("by the hook")
            raise PermissionError


type Store = MemoryRepository | Repository


class Heard:
    """The warnings a store logs while a test runs."""

    def __init__(self) -> None:
        self.warnings: list[str] = []

    def warning(self, message: str) -> None:
        self.warnings.append(message)


@pytest.fixture
def heard(monkeypatch: pytest.MonkeyPatch) -> Heard:
    listening = Heard()
    monkeypatch.setattr(unit_of_work, "logger", listening)
    monkeypatch.setattr(memory_unit, "logger", listening)
    return listening


def with_one_order(store: Store) -> Store:
    ana = Customer(id="ana", name="Ana")
    lines = [
        Line(id="desk", order_id="o-1", product="desk"),
        Line(id="chair", order_id="o-1", product="chair", quantity=4),
    ]
    store.save(ana)
    store.save(
        Order(
            id="o-1", number="1", tags=["new"], customer_id="ana", customer=ana, lines=lines
        )
    )
    return store


@pytest.fixture(params=["memory", *ENGINES])
def store(request: pytest.FixtureRequest) -> Store:
    """One order of two lines and its customer, in memory and over each engine."""
    if request.param == "memory":
        return with_one_order(MemoryRepository(hooks=hooks))
    return with_one_order(Repository(fresh(request.param, sales.metadata), hooks))


def stored(store: Store) -> tuple[Any, ...]:
    """What anybody reads afterwards: the order, its lines and its customer."""
    with store.context() as unit:
        order = unit.get(Order, "o-1")
        assert order is not None and order.customer is not None
        return (
            order.number,
            tuple(order.tags),
            order.customer.name,
            tuple(sorted((line.id, line.product, line.quantity) for line in order.lines)),
        )


BEFORE = ("1", ("new",), "Ana", (("chair", "chair", 4), ("desk", "desk", 1)))


def the_order(unit: Store) -> Order:
    order = unit.get(Order, "o-1")
    assert order is not None
    return order


def undone(store: Store, work: Callable[[Store, Order], None]) -> Order:
    """The order a block read, once `work` was done with it and the block raised."""
    read: list[Order] = []
    with pytest.raises(LookupError), store.context() as unit:
        read.append(the_order(unit))
        work(unit, read[0])
        raise LookupError
    return read[0]


# ------------------------------------------------------------------ each case, by its name


def test_a_block_that_only_reads_says_nothing(store: Store, heard: Heard):
    with store.context() as unit:
        order = unit.get(Order, "o-1")
        assert order is not None and order.customer is not None
        assert (order.customer.name, len(order.lines)) == ("Ana", 2)

    assert heard.warnings == []
    assert stored(store) == BEFORE


def renumbered(order: Order) -> None:
    order.number = "2"


def tagged(order: Order) -> None:
    order.tags.append("urgent")


def line_changed(order: Order) -> None:
    next(line for line in order.lines if line.id == "desk").quantity = 7


def line_added(order: Order) -> None:
    order.lines = [*order.lines, Line(id="lamp", order_id="o-1", product="lamp")]


def line_dropped(order: Order) -> None:
    order.lines = [line for line in order.lines if line.id != "chair"]


def customer_renamed(order: Order) -> None:
    assert order.customer is not None
    order.customer.name = "Beatriz"


CHANGES = [
    pytest.param(renumbered, "Order", id="a value assigned"),
    pytest.param(tagged, "Order", id="a value changed inside"),
    pytest.param(line_changed, "Line", id="a line changed"),
    pytest.param(line_added, "Order", id="a line added"),
    pytest.param(line_dropped, "Order", id="a line dropped"),
    pytest.param(customer_renamed, "Customer", id="the customer changed"),
]


@pytest.mark.parametrize(("change", "changed"), CHANGES)
def test_what_was_never_saved_is_put_back_and_named(
    store: Store, heard: Heard, change: Callable[[Order], None], changed: str
):
    with store.context() as unit:
        order = unit.get(Order, "o-1")
        assert order is not None
        change(order)

    assert [said.split(" changed inside")[0] for said in heard.warnings] == [changed]
    assert "o-1" not in heard.warnings[0]
    assert stored(store) == BEFORE


@pytest.mark.parametrize(("change", "changed"), CHANGES)
def test_what_changed_after_the_save_is_put_back_and_named(
    store: Store, heard: Heard, change: Callable[[Order], None], changed: str
):
    with store.context() as unit:
        order = unit.get(Order, "o-1")
        assert order is not None and order.customer is not None
        order.number = "1-B"
        unit.save(order)
        change(order)

    assert [said.split(" changed inside")[0] for said in heard.warnings] == [changed]
    assert stored(store) == ("1-B", *BEFORE[1:])


def test_a_save_writes_the_parts_and_never_another_aggregate(store: Store, heard: Heard):
    """The lines are the order's; the customer is saved by its own save."""
    with store.context() as unit:
        order = unit.get(Order, "o-1")
        assert order is not None
        line_changed(order)
        customer_renamed(order)
        unit.save(order)

    assert [said.split(" changed inside")[0] for said in heard.warnings] == ["Customer"]
    assert stored(store) == (
        "1",
        ("new",),
        "Ana",
        (("chair", "chair", 4), ("desk", "desk", 7)),
    )


def test_the_customer_saved_stays_though_the_order_that_points_at_it_was_not(
    store: Store, heard: Heard
):
    with store.context() as unit:
        order = unit.get(Order, "o-1")
        assert order is not None and order.customer is not None
        order.number = "2"
        customer_renamed(order)
        unit.save(order.customer)

    assert [said.split(" changed inside")[0] for said in heard.warnings] == ["Order"]
    assert stored(store) == ("1", ("new",), "Beatriz", BEFORE[3])


def test_a_block_that_raises_leaves_everything_as_it_was(store: Store, heard: Heard):
    with pytest.raises(LookupError):
        with store.context() as unit:
            order = unit.get(Order, "o-1")
            assert order is not None and order.customer is not None
            for change in (renumbered, tagged, line_changed, line_added, customer_renamed):
                change(order)
            unit.save(order)
            unit.save(order.customer)
            order.number = "3"
            raise LookupError

    assert heard.warnings == []
    assert stored(store) == BEFORE


# ------------------------------------------------------------------ a write past the aggregate


def closed_by_criteria(unit: Store) -> None:
    assert unit.update_all(Order, Criteria(), {"number": "closed"}) == 1


def closed_by_an_upsert(unit: Store) -> None:
    closed = Order(id="o-1", number="closed", customer_id="ana")
    assert unit.upsert(closed, on=("id",), update=("number",)).written == 1


PAST_THE_AGGREGATE = [
    pytest.param(closed_by_criteria, id="by criteria"),
    pytest.param(closed_by_an_upsert, id="an upsert"),
]


@pytest.mark.parametrize("close", PAST_THE_AGGREGATE)
def test_the_record_in_hand_says_what_was_written_past_it(
    store: Store, heard: Heard, close: Callable[[Store], None]
):
    """The block read the order before it was closed. What else changed on it is still to be
    saved."""
    with store.context() as unit:
        order = the_order(unit)
        order.tags.append("urgent")

        close(unit)

        assert the_order(unit) is order
        assert (order.number, order.tags, order.version) == ("closed", ["new", "urgent"], 2)
        unit.save(order)

    assert heard.warnings == []
    assert stored(store) == ("closed", ("new", "urgent"), *BEFORE[2:])


@pytest.mark.parametrize("close", PAST_THE_AGGREGATE)
def test_what_was_written_past_the_record_is_not_the_save_of_what_else_changed(
    store: Store, heard: Heard, close: Callable[[Store], None]
):
    with store.context() as unit:
        order = the_order(unit)
        order.tags.append("urgent")
        line_dropped(order)
        close(unit)

    assert [said.split(" changed inside")[0] for said in heard.warnings] == ["Order"]
    assert (order.number, order.tags, order.version) == ("closed", ["new"], 2)
    assert stored(store) == ("closed", *BEFORE[1:])


@pytest.mark.parametrize("close", PAST_THE_AGGREGATE)
def test_what_was_written_past_the_record_stands_over_a_value_never_saved(
    store: Store, heard: Heard, close: Callable[[Store], None]
):
    with store.context() as unit:
        order = the_order(unit)
        order.number = "never saved"
        close(unit)

    assert heard.warnings == []
    assert (order.number, order.version) == ("closed", 2)
    assert stored(store) == ("closed", *BEFORE[1:])


@pytest.mark.parametrize("close", PAST_THE_AGGREGATE)
def test_what_was_written_past_the_record_is_undone_with_its_block(
    store: Store, close: Callable[[Store], None]
):
    order = undone(store, lambda unit, order: close(unit))

    assert (order.number, order.version) == ("1", 1)
    order.number = "2"
    store.save(order)
    assert stored(store) == ("2", *BEFORE[1:])


def test_a_record_removed_by_criteria_is_there_again_when_the_block_is_undone(store: Store):
    def removed(unit: Store, order: Order) -> None:
        unit.save(Customer(id="bea", name="Beatriz"))
        bea = Criteria(selection=Condition(field="name", value="Beatriz"))
        assert unit.remove_all(Customer, bea) == 1
        assert unit.get(Customer, "bea") is None

    undone(store, removed)

    assert store.get(Customer, "bea") is None
    assert stored(store) == BEFORE


# ------------------------------------------------------------------ a value changed inside


def test_a_value_changed_inside_after_its_save_is_undone_too(store: Store):
    def tagged_twice(unit: Store, order: Order) -> None:
        order.tags.append("saved")
        unit.save(order)
        order.tags.append("after the save")

    order = undone(store, tagged_twice)

    assert order.tags == ["new"]
    order.number = "2"
    store.save(order)
    assert stored(store) == ("2", *BEFORE[1:])


def test_what_a_hook_changed_inside_before_it_refused_the_save_is_undone(store: Store):
    """The caller's change stays, to be saved once the order is right."""
    order = the_order(store)
    order.number = "refused"
    order.tags.append("by the caller")

    with pytest.raises(PermissionError):
        store.save(order)

    assert (order.number, order.tags, order.version) == (
        "refused",
        ["new", "by the caller"],
        1,
    )
    order.number = "2"
    store.save(order)
    assert stored(store) == ("2", ("new", "by the caller"), *BEFORE[2:])


# ------------------------------------------------------------------ blocks nobody wrote


class Block:
    """What one block holds as it goes: its unit of work and the two records it changes."""

    def __init__(self, unit: Store, chance: random.Random) -> None:
        self.unit, self.chance = unit, chance
        order = unit.get(Order, "o-1")
        assert order is not None and order.customer is not None
        self.order, self.customer = order, order.customer
        self.order_changed = self.customer_changed = False

    def renumber(self) -> None:
        self.order.number = str(self.chance.randrange(1000))

    def tag(self) -> None:
        self.order.tags.append(str(self.chance.randrange(1000)))

    def change_a_line(self) -> None:
        for line in sorted(self.order.lines, key=lambda one: one.id)[:1]:
            line.quantity = self.chance.randrange(1000)

    def add_a_line(self) -> None:
        added = Line(id=str(self.chance.randrange(2**30)), order_id="o-1", product="lamp")
        self.order.lines = [*self.order.lines, added]

    def drop_a_line(self) -> None:
        first = min((line.id for line in self.order.lines), default=None)
        self.order.lines = [line for line in self.order.lines if line.id != first]

    def rename_the_customer(self) -> None:
        self.customer.name = str(self.chance.randrange(1000))

    def save_the_order(self) -> None:
        self.unit.save(self.order)

    def save_the_customer(self) -> None:
        self.unit.save(self.customer)

    def read_again(self) -> None:
        assert self.unit.get(Order, "o-1") is self.order
        assert self.unit.get(Customer, "ana") is self.customer

    def close_every_order(self) -> None:
        self.unit.update_all(Order, Criteria(), {"number": "closed"})

    def overwrite_the_number(self) -> None:
        overwritten = Order(
            id="o-1", number=str(self.chance.randrange(1000)), customer_id="ana"
        )
        self.unit.upsert(overwritten, on=("id",), update=("number",))

    def overwrite_the_customer(self) -> None:
        overwritten = Customer(id="ana", name=str(self.chance.randrange(1000)))
        self.unit.upsert(overwritten, on=("id",))

    def join(self) -> None:
        with self.unit.context() as inside:
            order = inside.get(Order, "o-1")
            assert order is not None and order is self.order
            order.number = str(self.chance.randrange(1000))


STEPS = [
    Block.renumber,
    Block.tag,
    Block.change_a_line,
    Block.add_a_line,
    Block.drop_a_line,
    Block.rename_the_customer,
    Block.save_the_order,
    Block.save_the_order,
    Block.save_the_customer,
    Block.read_again,
    Block.close_every_order,
    Block.overwrite_the_number,
    Block.overwrite_the_customer,
    Block.join,
]


def ended(store: Store, heard: Heard, seed: int, steps: list[Callable[[Block], None]]) -> Any:
    """Runs a block of these steps, which raises one time in four, and answers all that can be
    seen of it afterwards: what the store holds, what the record in hand says, what it recorded
    and what the log names."""
    chance = random.Random(seed)
    heard.warnings.clear()
    raises = chance.random() < 0.25
    held: list[Block] = []
    try:
        with store.context() as unit:
            held.append(Block(unit, chance))
            for step in steps:
                step(held[0])
            if raises:
                raise LookupError
    except LookupError:
        pass
    order, customer = held[0].order, held[0].customer
    told = [getattr(event, "changes", None) for event in order.pull_events()]
    named = [said.split(" changed inside")[0] for said in heard.warnings]
    # Compared with the stored one, not between stores: a save of what did not change raises the
    # version in memory, and writes nothing on an engine.
    assert order.version == the_order(store).version
    in_hand = (order.number, order.tags, customer.name)
    return raises, stored(store), in_hand, told, named


@pytest.mark.parametrize("seed", range(4))
def test_a_block_ends_the_same_whatever_it_did(engine_url: str, heard: Heard, seed: int):
    database = fresh(engine_url, sales.metadata)
    chance = random.Random(seed)
    for _ in range(40):
        with database.engine.begin() as connection:
            for table in reversed(sales.metadata.sorted_tables):
                connection.execute(delete(table))
        stores = [with_one_order(MemoryRepository()), with_one_order(Repository(database))]
        blocks: list[tuple[int, list[str]]] = []
        for _ in range(chance.randint(1, 4)):
            steps = [chance.choice(STEPS) for _ in range(chance.randint(1, 8))]
            of_block = chance.randrange(2**30)
            blocks.append((of_block, [step.__name__ for step in steps]))

            answers = [ended(store, heard, of_block, steps) for store in stores]

            assert answers[0] == answers[1], blocks
