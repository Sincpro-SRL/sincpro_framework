"""A record in hand answers once its unit of work was undone, as it was when the unit first had it.

A write that is refused is told by whoever catches it, and it is told with the record: which order,
at which version. SQLAlchemy expires every record of a transaction it undoes and reads each one
again on its next access, through a session that runs nothing more — so on a database that sentence
raised an error of its own, and on `MemoryRepository`, where the tests of a Feature run, it did not.

    read here       as it was read; what the block did to it is undone with the block
    handed over     as the caller had it, what it had changed still to be saved
    new             as the caller had it, never stored
"""

import gc
import weakref
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from typing import Any

import pytest
from sqlalchemy import Column, ForeignKey, Integer, Text, UniqueConstraint
from sqlalchemy.orm import registry

from sincpro_framework.data_layer.orm import (
    Database,
    JsonText,
    Repository,
    TableRelation,
    map_aggregates,
)
from sincpro_framework.data_layer.orm.sqlalchemy.domain.relations import Orphans
from sincpro_framework.data_layer.orm.sqlalchemy.domain.transaction import Writes
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.read_after_rollback import (
    REMEMBERED,
    SNAPSHOT,
)
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Criteria, Entity, computed, exceptions
from sincpro_framework.ddd.events import ChangeTrackingMixin, EntityUpdated
from sincpro_framework.exceptions import ProgrammingError

from .engines import ENGINES, fresh


@dataclass(kw_only=True)
class OrderLine(Entity):
    order_id: str = ""
    product: str = ""


@dataclass(kw_only=True)
class Order(ChangeTrackingMixin, Entity):
    number: str = ""
    total: int = 0
    paid: int = 0
    tags: list[str] = field(default_factory=list)
    lines: list[OrderLine] = field(default_factory=list)
    balance: int = computed(sql=lambda table: table.total - table.paid, default=0)


sales = registry()
order_table = entity_table(
    "undone_order",
    sales.metadata,
    Column("number", Text, nullable=False),
    Column("total", Integer, nullable=False),
    Column("paid", Integer, nullable=False),
    Column("tags", JsonText),
    UniqueConstraint("number"),
)
line_table = entity_table(
    "undone_order_line",
    sales.metadata,
    Column("order_id", Text, ForeignKey("undone_order.id"), nullable=False),
    Column("product", Text, nullable=False),
)
map_aggregates(
    sales,
    {Order: order_table, OrderLine: line_table},
    relations={
        Order: {
            "lines": TableRelation.foreign_key(
                OrderLine, identified_by="order_id", orphans=Orphans.DELETE
            )
        }
    },
)


class SomethingElseFailed(Exception):
    """What makes a unit of work fail when no write of it was refused."""


@pytest.fixture(params=ENGINES)
def database(request) -> Iterator[Database]:
    store = fresh(request.param, sales.metadata)
    yield store
    store.engine.dispose()


@pytest.fixture
def repository(database: Database) -> Repository:
    store = Repository(database)
    store.save(Order(id="A", number="A-1", total=100, tags=["wholesale"]))
    return store


def read(repository: Repository, identity: str = "A") -> Order:
    order = repository.get(Order, identity)
    assert order is not None
    return order


def read_whole(repository: Repository, identity: str = "A") -> Order:
    """The order with its lines: what a caller that changes them holds."""
    with repository.context():
        order = read(repository, identity)
        assert order.lines is not None
    return order


def products(repository: Repository, identity: str = "A") -> list[str]:
    return sorted(line.product for line in read_whole(repository, identity).lines)


def saved_by_somebody_else(repository: Repository) -> None:
    order = read(repository)
    order.paid += 1
    repository.save(order)


# --- a write of the block was refused -----------------------------------------------------------


def test_the_block_that_catches_a_refused_write_can_say_which_record_it_was(
    repository: Repository,
):
    repository.save(Order(id="B", number="B-1"))

    with pytest.raises(LookupError, match="A-1 at version 1, of 100"):
        with repository.context() as unit:
            order = unit.get(Order, "A")
            assert order is not None
            order.number, order.total = "B-1", 120
            try:
                unit.save(order)
            except exceptions.DuplicateAggregate as error:
                raise LookupError(
                    f"{order.number} at version {order.version}, of {order.total}"
                ) from error


def test_a_record_handed_over_is_left_as_the_caller_had_it(repository: Repository):
    order = read(repository)
    saved_by_somebody_else(repository)
    order.total = 120

    with pytest.raises(exceptions.StaleAggregate):
        repository.save(order)

    assert (order.number, order.total, order.version) == ("A-1", 120, 1)
    assert order.balance == 100  # as it was read: the database never worked it out for 120
    with pytest.raises(exceptions.StaleAggregate):
        repository.save(order)  # still what somebody else overtook, and told again


def test_what_the_caller_had_changed_is_still_to_be_saved(repository: Repository):
    order = read(repository)
    order.total = 120
    order.tags.append("urgent")
    with pytest.raises(SomethingElseFailed):
        with repository.context() as unit:
            unit.save(order)
            assert order.version == 2
            raise SomethingElseFailed

    assert (order.total, order.tags, order.version) == (120, ["wholesale", "urgent"], 1)
    repository.save(order)

    stored = read(repository)
    assert (stored.total, stored.tags, stored.version) == (120, ["wholesale", "urgent"], 2)


def test_a_batch_that_is_refused_leaves_every_record_as_it_was(repository: Repository):
    repository.save(Order(id="B", number="B-1", total=10))
    first, second = read(repository, "B"), read(repository)
    saved_by_somebody_else(repository)
    first.total, second.total = 11, 120

    with pytest.raises(exceptions.StaleAggregate):
        repository.save([first, second])

    assert [(one.total, one.version) for one in (first, second)] == [(11, 1), (120, 1)]
    repository.save(first)
    assert (read(repository, "B").total, first.version) == (11, 2)


def test_a_new_record_that_collided_is_new_again(repository: Repository):
    order = Order(id="C", number="A-1", total=7, lines=[OrderLine(id="1", product="tea")])

    with pytest.raises(exceptions.DuplicateAggregate):
        repository.save(order)

    assert (order.is_new, order.number, order.total) == (True, "A-1", 7)
    assert [(line.product, line.is_new) for line in order.lines] == [("tea", True)]
    order.number = "C-1"
    repository.save(order)
    stored = read(repository, "C")
    assert (stored.number, stored.version) == ("C-1", 1)
    assert products(repository, "C") == ["tea"]


def test_a_removal_that_is_refused_leaves_the_record_in_hand(repository: Repository):
    order = read(repository)
    saved_by_somebody_else(repository)

    with pytest.raises(exceptions.StaleAggregate):
        repository.remove(order)

    assert (order.number, order.version) == ("A-1", 1)
    assert repository.get(Order, "A") is not None


@pytest.mark.filterwarnings("ignore:Session's state has been changed")
def test_a_block_that_goes_on_after_a_refused_write_is_told_what_to_do(
    repository: Repository,
):
    with pytest.raises(ProgrammingError, match=r"savepoint\(\)"):
        with repository.context() as unit:
            with pytest.raises(exceptions.DuplicateAggregate):
                unit.save(Order(id="D", number="A-1"))
            unit.save(Order(id="E", number="E-1"))

    assert repository.get(Order, "E") is None


# --- the block itself failed --------------------------------------------------------------------


def failed_unit(repository: Repository, change: Callable[[Any, Order], None]) -> Order:
    """The record a unit of work read and changed, once the unit was undone."""
    order = None
    with pytest.raises(SomethingElseFailed):
        with repository.context() as unit:
            order = unit.get(Order, "A")
            assert order is not None
            change(unit, order)
            raise SomethingElseFailed
    assert order is not None
    return order


def assigned(unit: Any, order: Order) -> None:
    order.total = 120


def assigned_and_saved(unit: Any, order: Order) -> None:
    order.total = 120
    unit.save(order)


def changed_inside(unit: Any, order: Order) -> None:
    order.tags.append("urgent")


def changed_inside_and_saved(unit: Any, order: Order) -> None:
    order.tags.append("urgent")
    unit.save(order)


def removed(unit: Any, order: Order) -> None:
    unit.remove(order)


def saved_after_a_failed_part(unit: Any, order: Order) -> None:
    with pytest.raises(SomethingElseFailed):
        with unit.savepoint():
            order.total = 1
            unit.save(order)
            raise SomethingElseFailed
    order.total = 120
    unit.save(order)


@pytest.mark.parametrize(
    "change",
    [
        assigned,
        assigned_and_saved,
        changed_inside,
        changed_inside_and_saved,
        removed,
        saved_after_a_failed_part,
    ],
)
def test_a_record_read_in_the_block_is_as_it_was_read(
    repository: Repository, change: Callable[[Any, Order], None]
):
    order = failed_unit(repository, change)

    assert (order.number, order.total, order.tags) == ("A-1", 100, ["wholesale"])
    assert (order.version, order.updated_at) == (1, read(repository).updated_at)
    order.paid = 40
    repository.save(order)
    stored = read(repository)
    assert (stored.total, stored.paid, stored.tags, stored.version) == (
        100,
        40,
        ["wholesale"],
        2,
    )


def test_an_event_of_a_write_that_never_was_is_not_told_twice(repository: Repository):
    order = read(repository)
    order.total = 120
    with pytest.raises(SomethingElseFailed):
        with repository.context() as unit:
            unit.save(order)
            raise SomethingElseFailed

    repository.save(order)

    recorded = order.pull_events()
    assert [type(one) for one in recorded] == [EntityUpdated]
    assert [one.changes["total"] for one in recorded if isinstance(one, EntityUpdated)] == [
        (100, 120)
    ]


def test_an_interruption_leaves_the_records_too(repository: Repository):
    """`KeyboardInterrupt`, the cancellation of a task: not an `Exception`, and undone alike."""
    order = None
    with pytest.raises(KeyboardInterrupt):
        with repository.context() as unit:
            order = unit.get(Order, "A")
            assert order is not None
            order.total = 120
            unit.save(order)
            raise KeyboardInterrupt

    assert order is not None
    assert (order.total, order.version) == (100, 1)


# --- its relations ------------------------------------------------------------------------------


@pytest.fixture
def with_lines(repository: Repository) -> Repository:
    order = read(repository)
    order.lines = [OrderLine(id="1", product="tea"), OrderLine(id="2", product="rice")]
    repository.save(order)
    return repository


def test_new_children_are_saved_with_their_root_after_a_failed_unit(with_lines: Repository):
    """The flush raised the version of each child: saved again, they were taken for copies of
    stored ones, and refused as stale."""
    order = read_whole(with_lines)
    order.lines = [*order.lines, OrderLine(id="3", product="salt")]
    with pytest.raises(SomethingElseFailed):
        with with_lines.context() as unit:
            unit.save(order)
            raise SomethingElseFailed

    versions = {line.product: line.version for line in order.lines}
    assert versions == {"tea": 1, "rice": 1, "salt": 0}
    with_lines.save(order)
    assert products(with_lines) == ["rice", "salt", "tea"]


def test_an_orphan_is_still_removed_when_its_root_is_saved_again(with_lines: Repository):
    order = read_whole(with_lines)
    order.lines = [line for line in order.lines if line.product == "tea"]
    with pytest.raises(SomethingElseFailed):
        with with_lines.context() as unit:
            unit.save(order)
            assert products(unit) == ["tea"]
            raise SomethingElseFailed
    assert products(with_lines) == ["rice", "tea"]

    with_lines.save(order)

    assert products(with_lines) == ["tea"]


def test_a_line_edited_as_a_copy_is_still_to_be_saved(with_lines: Repository):
    """The save puts the stored record in the place of its copy: undone, the root holds the copy
    again, with what the caller had written on it."""
    order = read_whole(with_lines)
    order.lines = [
        replace(line, product="oats") if line.product == "tea" else line
        for line in order.lines
    ]
    with pytest.raises(SomethingElseFailed):
        with with_lines.context() as unit:
            unit.save(order)
            raise SomethingElseFailed
    assert sorted(line.product for line in order.lines) == ["oats", "rice"]

    with_lines.save(order)

    assert products(with_lines) == ["oats", "rice"]


def test_a_relation_the_block_assigned_is_not_held(with_lines: Repository):
    """It is undone with the block, and what it held before nobody read: it is asked for again."""
    order = failed_unit(with_lines, lambda unit, one: setattr(one, "lines", []))

    with pytest.raises(exceptions.RelationNotResolved):
        order.lines
    order.paid = 1
    with_lines.save(order)
    assert products(with_lines) == ["rice", "tea"]


# --- a part of the unit of work -----------------------------------------------------------------


def undone_part(unit: Any, change: Callable[[], None]) -> None:
    with pytest.raises(SomethingElseFailed):
        with unit.savepoint():
            change()
            raise SomethingElseFailed


@pytest.mark.parametrize("writes", list(Writes))
@pytest.mark.parametrize("change", [assigned, assigned_and_saved, changed_inside])
def test_a_record_of_an_undone_savepoint_answers_after_the_unit_committed(
    repository: Repository, change: Callable[[Any, Order], None], writes: Writes
):
    with repository.context(writes=writes) as unit:
        order = unit.get(Order, "A")
        assert order is not None
        order.paid = 40
        unit.save(order)
        undone_part(unit, lambda: change(unit, order))

    assert (order.total, order.paid, order.tags) == (100, 40, ["wholesale"])
    assert (order.version, order.balance) == (2, 60)


def updated_by_a_statement(unit: Any) -> None:
    unit.update_all(Order, Criteria(), {"paid": 40, "number": "A-9"})


def upserted(unit: Any) -> None:
    unit.upsert(Order(id="A", number="A-9", total=100, paid=40), on=("id",))


@pytest.mark.parametrize("in_hand", [True, False])
@pytest.mark.parametrize("write", [updated_by_a_statement, upserted])
def test_what_a_statement_wrote_in_an_undone_savepoint_is_on_no_record(
    repository: Repository, write: Callable[[Any], None], in_hand: bool
):
    """Written past the records of the session: the one in hand said it, and so did the one read
    after it, inside the savepoint."""
    with repository.context() as unit:
        held = [read(unit)] if in_hand else []

        def written_and_read() -> None:
            write(unit)
            held.append(read(unit))
            assert (held[0].paid, held[0].balance) == (40, 60)

        undone_part(unit, written_and_read)
        order = held[0]
        assert (order.number, order.paid, order.balance, order.version) == ("A-1", 0, 100, 1)
        order.total = 120
        unit.save(order)

    assert (order.total, order.balance, order.version) == (120, 120, 2)
    assert (read(repository).total, read(repository).number) == (120, "A-1")


def test_a_statement_of_a_savepoint_that_ended_well_is_undone_with_the_one_around_it(
    repository: Repository,
):
    with repository.context() as unit:
        order = unit.get(Order, "A")
        assert order is not None

        def written_in_a_part_of_its_own() -> None:
            with unit.savepoint():
                upserted(unit)
            assert order.paid == 40

        undone_part(unit, written_in_a_part_of_its_own)
        assert (order.paid, order.version) == (0, 1)


def test_a_new_record_of_an_undone_savepoint_is_new_again(repository: Repository):
    order = Order(id="F", number="F-1", total=3)
    with repository.context() as unit:
        undone_part(unit, lambda: unit.save(order))

        assert (order.is_new, order.total) == (True, 3)
        unit.save(order)

    assert (read(repository, "F").total, order.version) == (3, 1)


def test_what_another_unit_of_work_committed_since_stands(repository: Repository):
    order = read(repository)
    with pytest.raises(SomethingElseFailed):
        with repository.context() as unit:
            unit.session.add(order)
            unit.session.expunge(order)
            with repository.context(separate=True) as another:
                order.total = 120
                another.save(order)
            raise SomethingElseFailed

    assert (order.total, order.version) == (120, 2)


# --- a session somebody opened by hand ----------------------------------------------------------


def test_a_session_rolled_back_by_hand_reads_again(
    database: Database, repository: Repository
):
    """Nothing of it is the framework's to put back: it goes on, and reads what is stored."""
    with database.open_session() as session:
        order = session.get(Order, "A")
        assert order is not None
        order.total = 120
        session.flush()
        session.rollback()
        saved_by_somebody_else(repository)

        assert (order.total, order.paid, order.version) == (100, 1, 2)


def test_a_long_unit_of_work_lets_go_of_records_that_hold_each_other(repository: Repository):
    """An import writes thousands in one unit: the order and the line that points back at it are
    collected once nobody has them in hand, what was remembered of them included."""
    with repository.context() as unit:
        order, line = Order(id="H", number="H-1"), OrderLine(product="tea")
        order.lines = [line]
        setattr(line, "held_by", order)
        unit.save(order)
        gone = weakref.ref(order)

        del order, line
        gc.collect()

        assert gone() is None


def test_a_unit_of_work_that_commits_holds_no_snapshot(database: Database):
    order = Order(id="G", number="G-1")
    with database.session() as session:
        session.add(order)
        session.flush()
        assert len(session.info[REMEMBERED]) == 1
    assert REMEMBERED not in session.info
    assert SNAPSHOT not in vars(order)


# --- a removal ----------------------------------------------------------------------------------


@pytest.mark.parametrize("store", [MemoryRepository, Repository])
def test_what_was_never_stored_cannot_be_removed(
    database: Database, store: type[MemoryRepository] | type[Repository]
):
    repository = store(database) if store is Repository else MemoryRepository()

    with pytest.raises(ProgrammingError, match="Order Z was never stored here"):
        repository.remove(Order(id="Z", number="Z-1"))


def test_what_was_removed_is_not_brought_back_by_a_save(repository: Repository):
    order = read(repository)
    repository.remove(order)

    with pytest.raises(ProgrammingError, match="was removed, by hand or as an orphan"):
        repository.save(order)
    assert repository.get(Order, "A") is None
