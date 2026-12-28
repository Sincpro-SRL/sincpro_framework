"""A read that claims rows holds the ones it hands over, and no other: whoever comes next finds the
rest free. In memory as on PostgreSQL; SQLite has no row locks, so there it is only read.
"""

import threading
from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import pytest
from sqlalchemy import Column, ForeignKey, Text
from sqlalchemy.orm import registry

from sincpro_framework.data_layer import exceptions
from sincpro_framework.data_layer.orm import Repository, map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Entity
from sincpro_framework.ddd.criteria import (
    Condition,
    CountMode,
    Criteria,
    Grouping,
    GroupingLevel,
    Pagination,
    Sort,
)
from sincpro_framework.ddd.criteria.domain.pagination import Offset
from sincpro_framework.ddd.editing.preview import read_only
from sincpro_framework.ddd.repositories import Hook, Hooks

from .engines import ENGINES, fresh


@dataclass(kw_only=True)
class Ticket(Entity):
    seat_id: str | None = None
    holder: str = ""


@dataclass(kw_only=True)
class Seat(Entity):
    code: str = ""
    zone: str = "stalls"
    buyer: str = ""
    tickets: list[Ticket] = field(default_factory=list)


venue = registry()
seat_table = entity_table(
    "claimed_seat",
    venue.metadata,
    Column("code", Text, nullable=False),
    Column("zone", Text, nullable=False),
    Column("buyer", Text, nullable=False),
)
ticket_table = entity_table(
    "claimed_ticket",
    venue.metadata,
    Column("seat_id", Text, ForeignKey("claimed_seat.id")),
    Column("holder", Text, nullable=False),
)
map_aggregates(venue, {Seat: seat_table, Ticket: ticket_table})

type Store = MemoryRepository | Repository

SEATS = ("A1", "A2", "A3", "A4", "A5")
hooks = Hooks(package=None)
shown: list[str] = []


@hooks.on(Seat)
class Shown(Hook[Seat]):
    def after_read(self, record: Seat) -> None:
        shown.append(record.code)


@pytest.fixture(params=["memory", *ENGINES])
def store(request) -> Store:
    """A venue of five free seats, in memory and over each engine."""
    found: Store = (
        MemoryRepository(hooks=hooks)
        if request.param == "memory"
        else Repository(fresh(request.param, venue.metadata), hooks=hooks)
    )
    found.save([Seat(code=code) for code in SEATS])
    shown.clear()
    return found


@pytest.fixture
def locking(store: Store) -> Store:
    """The same venue, on a store that holds rows."""
    if isinstance(store, Repository) and store.database.engine.dialect.name == "sqlite":
        pytest.skip("SQLite has no row locks")
    return store


def free(limit: int | None = None, count: CountMode = CountMode.CAPPED) -> Criteria:
    """The free seats by their code — `limit` of them, or the page nobody chose."""
    asked = Criteria(
        selection=Condition(field="buyer", value=""), order=(Sort(field="code"),), count=count
    )
    if limit is None:
        return asked
    return asked.model_copy(update={"pagination": Pagination(limit=limit)})


def codes(seats) -> list[str]:
    return [seat.code for seat in seats]


@contextmanager
def another_buyer(
    store: Store, takes: Callable[[Store], Any], then: Callable[[Store], None] | None = None
) -> Generator[threading.Event]:
    """Another buyer, on a thread and in a transaction of their own, who holds what `takes` claims
    while the block runs — until the event is set, or the block ends. Then `then`, and they leave.
    """
    claimed, leaves = threading.Event(), threading.Event()

    def buys() -> None:
        with store.context() as unit:
            try:
                takes(unit)
            finally:
                claimed.set()
            leaves.wait(timeout=20)
            if then is not None:
                then(unit)

    with ThreadPoolExecutor(max_workers=1) as elsewhere:
        buying = elsewhere.submit(buys)
        assert claimed.wait(timeout=20)
        try:
            yield leaves
        finally:
            leaves.set()
        buying.result()


def takes_the_first(unit: Store) -> None:
    seat = unit.first(Seat, free(), for_update=True, skip_locked=True)
    assert seat is not None and seat.code == "A1"


def sells_the_first(unit: Store) -> None:
    seat = unit.get_by(Seat, code="A1")
    assert seat is not None
    seat.buyer = "ana"
    unit.save(seat)


def removes_the_first(unit: Store) -> None:
    unit.remove(unit.get_by(Seat, code="A1"))


def test_the_first_record_is_the_only_one_read(store: Store):
    first = store.first(Seat, free())

    assert first is not None
    assert (first.code, shown) == ("A1", ["A1"])


def test_the_first_record_of_a_page_further_on(store: Store):
    third = store.first(
        Seat, free().model_copy(update={"pagination": Pagination(strategy=Offset(rows=2))})
    )
    after_the_second = free().resuming_from(store.search(Seat, free(limit=2)).cursor)

    same = store.first(Seat, after_the_second)
    assert third is not None and same is not None
    assert (third.code, same.code) == ("A3", "A3")


def test_each_buyer_takes_the_first_seat_nobody_holds(locking: Store):
    with another_buyer(locking, takes_the_first), locking.context() as unit:
        second = unit.first(Seat, free(), for_update=True, skip_locked=True)
        third = unit.first(
            Seat,
            free().model_copy(update={"pagination": Pagination(strategy=Offset(rows=1))}),
            for_update=True,
            skip_locked=True,
        )

    assert second is not None and third is not None
    assert (second.code, third.code) == ("A2", "A3")


def test_a_batch_holds_its_own_rows_and_leaves_the_rest(locking: Store):
    def takes_two(unit: Store) -> None:
        assert codes(unit.search(Seat, free(2), for_update=True, skip_locked=True)) == [
            "A1",
            "A2",
        ]

    with another_buyer(locking, takes_two), locking.context() as unit:
        rest = unit.search(Seat, free(), for_update=True, skip_locked=True)

    assert codes(rest) == ["A3", "A4", "A5"]


@pytest.mark.parametrize(
    ("limit", "more"), [(2, True), (4, True), (5, False), (6, False), (0, False)]
)
def test_a_claimed_page_says_whether_more_follow_as_any_page_does(
    store: Store, limit: int, more: bool
):
    with store.context() as unit:
        claimed = unit.search(Seat, free(limit), for_update=True)

    asked = store.search(Seat, free(limit))
    assert codes(claimed) == codes(asked) == list(SEATS[:limit])
    assert (claimed.cursor is not None, asked.cursor is not None) == (more, more)
    assert claimed.count == asked.count


def test_a_claimed_page_walked_to_its_end(store: Store):
    walked, page = [], free(2)
    with store.context() as unit:
        while True:
            claimed = unit.search(Seat, page, for_update=True)
            walked.append(codes(claimed))
            if claimed.cursor is None:
                break
            page = page.resuming_from(claimed.cursor)

    assert walked == [["A1", "A2"], ["A3", "A4"], ["A5"]]


@pytest.mark.parametrize(
    ("flags", "said"),
    [
        ({"skip_locked": True}, "ask for one with for_update=True"),
        ({"nowait": True}, "ask for one with for_update=True"),
        ({"for_update": True, "skip_locked": True, "nowait": True}, "ask for one"),
    ],
)
def test_a_claim_nobody_could_hold_is_refused_by_every_store(
    store: Store, flags: dict[str, bool], said: str
):
    with store.context() as unit:
        with pytest.raises(exceptions.ProgrammingError, match=said):
            unit.search(Seat, free(), **flags)
    with pytest.raises(exceptions.ProgrammingError, match="needs a unit of work"):
        store.first(Seat, free(), for_update=True)
    with store.context() as unit, read_only():
        with pytest.raises(exceptions.ProgrammingError, match="inside a preview"):
            unit.first(Seat, free(), for_update=True)


@pytest.mark.parametrize("then", [sells_the_first, removes_the_first])
def test_a_seat_waited_for_and_gone_by_then_is_not_handed_over(
    locking: Store, then: Callable[[Store], None]
):
    """Without `skip_locked` the next buyer waits; what they are handed is the first seat that is
    free once they stop waiting."""
    with another_buyer(locking, takes_the_first, then) as leaves, locking.context() as unit:
        threading.Timer(0.2, leaves.set).start()
        bought = unit.first(Seat, free(), for_update=True)

    assert bought is not None and bought.code == "A2"


def test_a_record_waited_for_is_handed_over_as_it_was_left(locking: Store):
    first = locking.get_by(Seat, code="A1")
    assert first is not None

    with another_buyer(locking, takes_the_first, sells_the_first) as leaves:
        with locking.context() as unit:
            threading.Timer(0.2, leaves.set).start()
            sold = unit.get(Seat, first.id, for_update=True)
    with another_buyer(
        locking, lambda unit: unit.get(Seat, first.id, True), removes_the_first
    ) as leaves:
        with locking.context() as unit:
            threading.Timer(0.2, leaves.set).start()
            gone = unit.get(Seat, first.id, for_update=True)

    assert sold is not None and (sold.buyer, sold.version) == ("ana", 2)
    assert gone is None


def sold_elsewhere(store: Store) -> None:
    """Ana buys the first seat, and it is written on its ticket, in a transaction of her own."""

    def buys() -> None:
        with store.context() as unit:
            seat = unit.get_by(Seat, code="A1")
            assert seat is not None
            seat.buyer = "ana"
            [ticket] = seat.tickets
            ticket.holder = "ana"
            unit.save(seat)

    with ThreadPoolExecutor(max_workers=1) as elsewhere:
        elsewhere.submit(buys).result()


@pytest.fixture
def ticketed(locking: Store) -> Store:
    """The same venue; the first seat has a ticket nobody holds."""
    seat = locking.get_by(Seat, code="A1")
    assert seat is not None
    seat.tickets = [Ticket(holder="nobody")]
    locking.save(seat)
    return locking


FIRST_SEAT = Criteria(selection=Condition(field="code", value="A1"))
CLAIMS: dict[str, Callable[[Store, Seat], Seat | None]] = {
    "get": lambda unit, seat: unit.get(Seat, seat.id, for_update=True),
    "get_by": lambda unit, seat: unit.get_by(Seat, code="A1", for_update=True),
    "one": lambda unit, seat: unit.one(Seat, FIRST_SEAT, for_update=True),
    "first": lambda unit, seat: unit.first(Seat, FIRST_SEAT, for_update=True),
    "search": lambda unit, seat: unit.search(Seat, FIRST_SEAT, for_update=True).first(),
}


@pytest.mark.parametrize("claim", CLAIMS.values(), ids=CLAIMS)
def test_a_record_read_before_another_wrote_it_is_claimed_as_its_row_is_now(
    ticketed: Store, claim: Callable[[Store, Seat], Seat | None]
):
    """What the block decides next, it decides over what it holds: not over a seat that was free
    when it first looked."""
    with ticketed.context() as unit:
        read = unit.get_by(Seat, code="A1")
        assert read is not None and [ticket.holder for ticket in read.tickets] == ["nobody"]
        sold_elsewhere(ticketed)
        claimed = claim(unit, read)

        assert claimed is not None and claimed is read
        assert claimed.buyer == "ana"
        assert [ticket.holder for ticket in claimed.tickets] == ["ana"]


@pytest.mark.parametrize("claim", CLAIMS.values(), ids=CLAIMS)
def test_what_the_block_changed_is_there_when_it_claims(
    store: Store, claim: Callable[[Store, Seat], Seat | None]
):
    with store.context() as unit:
        read = unit.get_by(Seat, code="A1")
        assert read is not None
        read.buyer = "bob"
        claimed = claim(unit, read)
        assert claimed is read
        unit.save(claimed)

    written = store.get_by(Seat, code="A1")
    assert written is not None and written.buyer == "bob"


def test_a_record_changed_here_and_written_by_another_is_not_handed_over(ticketed: Store):
    """The change was decided over a seat that is no longer so. In memory both hold one object."""
    if isinstance(ticketed, MemoryRepository):
        pytest.skip("one block sees what another wrote before it commits")
    with pytest.raises(exceptions.StaleAggregate, match="Seat"), ticketed.context() as unit:
        read = unit.get_by(Seat, code="A1")
        assert read is not None
        read.buyer = "bob"
        sold_elsewhere(ticketed)
        unit.first(Seat, FIRST_SEAT, for_update=True)


def first_of_each_zone(limit: int = 1) -> Criteria:
    """The free seats at the front of each zone."""
    return free(limit).model_copy(
        update={"grouping": Grouping(group_by=(GroupingLevel(field="zone"),))}
    )


def test_the_first_of_each_group_are_the_ones_held(locking: Store):
    """One seat of each zone, or one job of each customer: the worker beside takes the rest."""
    locking.save([Seat(code="B1", zone="balcony"), Seat(code="B2", zone="balcony")])

    def takes_the_front(unit: Store) -> None:
        front = unit.search(Seat, first_of_each_zone(), for_update=True, skip_locked=True)
        assert codes(front) == ["B1", "A1"]

    with another_buyer(locking, takes_the_front), locking.context() as unit:
        fronts_left = unit.search(
            Seat, first_of_each_zone(2), for_update=True, skip_locked=True
        )
        rest = unit.search(Seat, free(), for_update=True, skip_locked=True)

    assert codes(fronts_left) == ["B2", "A2"]
    assert codes(rest) == ["A2", "A3", "A4", "A5", "B2"]
