"""The unit of work of the repository in memory keeps the promises the database's keeps, so a
Feature that writes in `context()` is tested without a database and without mocking the block:
everything or nothing, a change never saved put back, a claimed row held until the block ends.
"""

import threading
import time
from dataclasses import dataclass, field
from typing import Any

import pytest

from sincpro_framework import DataTransferObject, Feature, UseFramework, exceptions
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import exceptions as ddd_exceptions
from sincpro_framework.ddd.criteria import Condition, Criteria
from sincpro_framework.ddd.entity import Entity
from sincpro_framework.ddd.entity.entity_collection import EntityCollection
from sincpro_framework.ddd.events import ChangeTrackingMixin, EntityUpdated
from sincpro_framework.ddd.repositories import Hook, Hooks


@dataclass
class Seat(Entity):
    code: str = ""
    holder: str = ""


class Seats(EntityCollection[Seat]):
    pass


@dataclass(kw_only=True)
class Venue(Entity):
    name: str = ""


@dataclass(kw_only=True)
class Show(ChangeTrackingMixin, Entity):
    title: str = ""
    genres: list[str] = field(default_factory=list)
    venue: Venue | None = None
    seats: list[Seat] = field(default_factory=list)


class Boom(Exception):
    pass


def a_hall(*codes: str) -> tuple[MemoryRepository, list[Seat]]:
    seats = [Seat(code=code) for code in codes]
    return MemoryRepository(*seats), seats


def seat_of(hall: MemoryRepository, seat: Seat) -> Seat:
    found = hall.get(Seat, seat.id)
    assert found is not None
    return found


def test_what_a_block_saved_stays_when_it_ends():
    hall, [seat] = a_hall("A1")

    with hall.context() as unit:
        held = unit.get(Seat, seat.id)
        assert held is not None
        held.holder = "ana"
        unit.save(held)

    assert seat_of(hall, seat).holder == "ana"


def test_a_block_that_raises_leaves_everything_as_it_was():
    hall, [first, second] = a_hall("A1", "A2")

    with pytest.raises(Boom):
        with hall.context() as unit:
            held = unit.get(Seat, first.id)
            assert held is not None
            held.holder = "ana"
            unit.save(held)
            unit.remove(unit.get(Seat, second.id))
            unit.save(Seat(code="B9"))
            unit.update_all(Seat, Criteria(), {"holder": "bo"})
            raise Boom

    kept = hall.fetch_all(Seats)
    assert sorted((one.code, one.holder) for one in kept) == [("A1", ""), ("A2", "")]
    assert first.holder == "" and first.version == 0  # the object held took its values back


def test_a_change_never_saved_is_put_back_when_the_block_ends():
    hall, [seat] = a_hall("A1")

    with hall.context() as unit:
        held = unit.get(Seat, seat.id)
        assert held is not None
        held.holder = "nobody saved this"

    assert seat_of(hall, seat).holder == ""


def test_a_block_that_only_read_leaves_the_very_objects_the_store_holds():
    """Two shows of one venue: after a block that read one of them, the venue renamed is renamed
    in both — none of them was left with a copy."""
    venue = Venue(name="Main hall")
    first = Show(title="Hamlet", venue=venue, seats=[Seat(code="A1")])
    shows = MemoryRepository(venue, first, Show(title="Othello", venue=venue))
    [seat] = first.seats

    with shows.context() as unit:
        held = unit.get(Show, first.id)
        assert held is not None and held.venue is not None
        assert (held.venue.name, len(held.seats)) == ("Main hall", 1)

    venue.name = "Small hall"
    shows.save(venue)
    assert first.seats[0] is seat
    assert {one.venue.name for one in shows.fetch_all(Show) if one.venue} == {"Small hall"}


def test_the_next_change_after_a_rollback_is_told_from_what_is_stored():
    show = Show(title="Hamlet", genres=["tragedy"])
    shows = MemoryRepository()
    shows.save(show)
    show.pull_events()
    with pytest.raises(Boom):
        with shows.context() as unit:
            held = unit.get(Show, show.id)
            assert held is not None and held is show
            held.title = "Never"
            held.genres.append("comedy")
            unit.save(held)
            raise Boom

    show.title = "Othello"
    shows.save(show)

    [told] = show.pull_events()
    assert isinstance(told, EntityUpdated)
    assert told.changes == {"title": ("Hamlet", "Othello")}


def test_a_refused_save_the_block_goes_on_after_is_undone_with_the_rest():
    """The block catches the refusal, changes the record again and raises for another reason: the
    caller has it as it handed it over."""
    hooks = Hooks(None)

    @hooks.on(Show)
    class Refuses(Hook[Show]):
        def before_save(self, show: Show) -> None:
            show.genres.append("by the hook")
            raise PermissionError

    shows = MemoryRepository(hooks=hooks)
    show = Show(title="Hamlet", genres=["tragedy"])

    with pytest.raises(Boom):
        with shows.context() as unit:
            with pytest.raises(PermissionError):
                unit.save(show)
            assert show.genres == ["tragedy"]
            show.genres.append("comedy")
            raise Boom

    assert (show.genres, show.version) == (["tragedy"], 0)
    assert shows.get(Show, show.id) is None


def test_a_record_with_slots_is_put_back():
    @dataclass(slots=True)
    class Ticket:
        id: str
        price: int = 0

    ticket = Ticket("t-1", 100)
    tickets = MemoryRepository(ticket)

    with tickets.context() as unit:
        held = unit.get(Ticket, "t-1")
        assert held is not None and held is ticket
        held.price = 90

    assert ticket.price == 100


def test_an_array_is_put_back_and_told_apart_by_its_values():
    numpy = pytest.importorskip("numpy")

    @dataclass(kw_only=True)
    class Passage(Entity):
        embedding: Any = None

    passage = Passage(embedding=numpy.array([0.1, 0.2]))
    passages = MemoryRepository(passage)

    with passages.context() as unit:
        held = unit.get(Passage, passage.id)
        assert held is not None
        held.embedding[0] = 9.0

    assert passage.embedding.tolist() == [0.1, 0.2]


def test_what_waits_for_the_end_runs_only_when_it_is_its_end():
    hall, _ = a_hall("A1")
    said: list[str] = []

    with hall.context() as unit:
        unit.after_commit(lambda: said.append("committed"))
        unit.after_rollback(lambda: said.append("never"))
    with pytest.raises(Boom):
        with hall.context() as unit:
            unit.after_commit(lambda: said.append("never"))
            unit.after_rollback(lambda: said.append("undone"))
            raise Boom

    assert said == ["committed", "undone"]
    with pytest.raises(exceptions.ProgrammingError, match="belongs to a unit of work"):
        hall.after_commit(lambda: None)


def test_a_block_inside_another_joins_it():
    hall, [seat] = a_hall("A1")

    with pytest.raises(Boom):
        with hall.context() as outer:
            with outer.context() as inner:
                held = inner.get(Seat, seat.id)
                assert held is not None
                held.holder = "ana"
                inner.save(held)
            raise Boom  # the outer one undoes what the inner one saved

    assert seat_of(hall, seat).holder == ""


# another thread writes in a block of its own -----------------------------------------------
def _on_another_thread(work) -> None:
    """`work` on a thread handed the context: a unit of work of its own, committed by itself."""
    from sincpro_framework.context import ContextExecutor

    with ContextExecutor(max_workers=1) as pool:
        pool.submit(work).result()


def test_a_write_another_thread_committed_survives_the_rollback_of_a_block_that_saved_it_before():
    """A block that raises undoes its own writes, never the one another block committed on top
    of them — what the database answers, where the second write waits for the first to end."""
    hall, [seat, untouched] = a_hall("A1", "A2")

    def bea_takes_it() -> None:
        with hall.context() as unit:
            held = seat_of(unit, seat)
            held.holder = "bea"
            unit.save(held)

    with pytest.raises(Boom):
        with hall.context() as unit:
            for one in (seat, untouched):
                held = seat_of(unit, one)
                held.holder = "ana"
                unit.save(held)
            _on_another_thread(bea_takes_it)
            raise Boom

    assert seat_of(hall, seat).holder == "bea"
    assert seat_of(hall, untouched).holder == ""  # nobody else wrote it: undone as ever


def test_a_record_another_thread_deleted_is_not_brought_back_by_a_rollback():
    hall, [seat] = a_hall("A1")

    with pytest.raises(Boom):
        with hall.context() as unit:
            held = seat_of(unit, seat)
            held.holder = "ana"
            unit.save(held)
            _on_another_thread(lambda: hall.remove(seat_of(hall, seat)))
            raise Boom

    assert hall.get(Seat, seat.id) is None


def test_a_write_another_thread_committed_survives_the_block_that_only_read_it():
    """The block that only read the record puts back what it changed without saving — never
    what the other thread saved."""
    hall, [seat] = a_hall("A1")

    def take() -> None:
        with hall.context() as unit:
            held = unit.get(Seat, seat.id)
            assert held is not None
            held.holder = "ana"
            unit.save(held)

    with hall.context() as unit:
        assert unit.get(Seat, seat.id) is not None
        _on_another_thread(take)

    assert seat_of(hall, seat).holder == "ana"


def test_a_record_another_thread_deleted_stays_deleted_after_the_block_that_only_read_it():
    hall, [seat] = a_hall("A1")

    with hall.context() as unit:
        assert unit.get(Seat, seat.id) is not None
        _on_another_thread(lambda: hall.remove(seat_of(hall, seat)))

    assert hall.get(Seat, seat.id) is None


def test_a_record_another_thread_replaced_stays_as_written_whatever_its_shape():
    """Not an `Entity`: no version moves on a save, and the store still knows it was written."""

    @dataclass
    class Note:
        id: str
        text: str = ""
        version: int = 1

    notes = MemoryRepository(Note("n-1", "draft"))

    with notes.context() as unit:
        assert unit.get(Note, "n-1") is not None
        _on_another_thread(lambda: notes.save(Note("n-1", "final")))

    assert notes.get(Note, "n-1") == Note("n-1", "final")


def test_work_handed_on_inside_a_block_never_joins_it_once_it_ended():
    """Submitted inside a block and run after it, on the same pooled thread: a block of its own,
    whose `after_commit` runs."""
    from sincpro_framework.context import ContextExecutor

    hall, _ = a_hall("A1")
    said: list[str] = []

    def late() -> None:
        with hall.context() as unit:
            unit.after_commit(lambda: said.append("late committed"))

    with ContextExecutor(max_workers=1) as pool:

        def opening():
            with hall.context():
                return pool.submit(late)

        pool.submit(opening).result().result()
    assert said == ["late committed"]


def test_a_change_never_saved_is_put_back_though_another_block_wrote_and_rolled_back():
    """The other block's write was undone, so nothing moved on: this block still puts back
    what it changed without saving."""
    hall, [seat] = a_hall("A1")

    def take_and_fail() -> None:
        with pytest.raises(Boom), hall.context() as unit:
            unit.save(seat_of(hall, seat))
            raise Boom

    with hall.context() as unit:
        seat_of(unit, seat).holder = "nobody saved this"
        _on_another_thread(take_and_fail)

    assert seat_of(hall, seat).holder == ""


def test_a_block_that_only_read_leaves_a_row_to_the_block_that_claimed_it():
    """The other block holds the row and has changed the seat, not saved it yet: this one, which
    only read it, ends without undoing that change."""
    hall, [seat] = a_hall("A1")
    changing, ended = threading.Event(), threading.Event()

    def ana_takes_it() -> None:
        with hall.context() as unit:
            held = unit.get(Seat, seat.id, for_update=True)
            assert held is not None
            held.holder = "ana"
            changing.set()
            ended.wait(5)
            unit.save(held)

    thread = threading.Thread(target=ana_takes_it)
    try:
        with hall.context() as unit:
            assert seat_of(unit, seat).holder == ""
            thread.start()
            assert changing.wait(5)
    finally:
        ended.set()
        thread.join()

    assert seat_of(hall, seat).holder == "ana"


def test_a_row_waited_for_is_put_back_to_what_the_other_block_left():
    """Read before the wait with nobody in it, and claimed once ana had taken it: a change of this
    block never saved goes back to ana, not to the empty seat it first read."""
    hall, [seat] = a_hall("A1")
    claimed = threading.Event()

    def ana_takes_it() -> None:
        with hall.context() as unit:
            held = unit.get(Seat, seat.id, for_update=True)
            assert held is not None
            claimed.set()
            time.sleep(0.1)
            held.holder = "ana"
            unit.save(held)

    thread = threading.Thread(target=ana_takes_it)
    with hall.context() as unit:
        assert seat_of(unit, seat).holder == ""
        thread.start()
        assert claimed.wait(5)
        held = unit.get(Seat, seat.id, for_update=True)
        assert held is not None and held.holder == "ana"
        held.holder = "nobody saved this"
    thread.join()

    assert seat_of(hall, seat).holder == "ana"


def test_a_claim_outside_a_unit_of_work_is_refused():
    hall, [seat] = a_hall("A1")

    with pytest.raises(exceptions.ProgrammingError, match="needs a unit of work"):
        hall.get(Seat, seat.id, for_update=True)


def test_a_claimed_row_is_held_until_the_block_ends():
    hall, [seat] = a_hall("A1")
    order: list[str] = []
    claimed = threading.Event()

    def first() -> None:
        with hall.context() as unit:
            unit.get(Seat, seat.id, for_update=True)
            claimed.set()
            time.sleep(0.2)
            order.append("first done")

    def second() -> None:
        claimed.wait()
        with hall.context() as unit:
            unit.get(Seat, seat.id, for_update=True)
            order.append("second claimed")

    threads = [threading.Thread(target=first), threading.Thread(target=second)]
    for one in threads:
        one.start()
    for one in threads:
        one.join()

    assert order == ["first done", "second claimed"]


def test_skip_locked_passes_over_and_nowait_refuses():
    hall, [held_by_other, free] = a_hall("A1", "A2")
    claimed, done = threading.Event(), threading.Event()

    def holder() -> None:
        with hall.context() as unit:
            unit.get(Seat, held_by_other.id, for_update=True)
            claimed.set()
            done.wait()

    thread = threading.Thread(target=holder)
    thread.start()
    claimed.wait()
    try:
        with hall.context() as unit:
            open_seats = unit.search(Seats, Criteria(), for_update=True, skip_locked=True)
            assert [one.code for one in open_seats] == [free.code]
            assert unit.get(Seat, held_by_other.id, for_update=True, skip_locked=True) is None
            with pytest.raises(ddd_exceptions.TimedOut):
                unit.get(Seat, held_by_other.id, for_update=True, nowait=True)
    finally:
        done.set()
        thread.join()


def test_one_and_get_by_claim_and_answer_not_found_as_the_engine():
    hall, [seat] = a_hall("A1")

    with hall.context() as unit:
        assert unit.get_by(Seat, True, code="A1") is seat
        assert (
            unit.one(Seat, Criteria(selection=Condition(field="code", value="A1")), True)
            is seat
        )
        with pytest.raises(ddd_exceptions.AggregateNotFound):
            unit.one(Seat, Criteria(selection=Condition(field="code", value="Z9")))


class CommandTakeSeat(DataTransferObject):
    code: str
    holder: str


class TakenElsewhere(ddd_exceptions.DomainError):
    pass


def test_a_feature_that_writes_in_a_unit_of_work_needs_no_mock():
    hall, _ = a_hall("A1")
    bus = UseFramework("memory-unit-of-work", log_after_execution=False)
    bus.add_dependency("repository", hall)

    @bus.feature(CommandTakeSeat)
    class TakeSeat(Feature):
        def execute(self, dto: CommandTakeSeat) -> None:
            with self.repository.context() as unit:
                seat = unit.get_by(Seat, True, code=dto.code)
                if seat.holder:
                    raise TakenElsewhere(f"{dto.code} is taken")
                seat.holder = dto.holder
                unit.save(seat)

    bus(CommandTakeSeat(code="A1", holder="ana"))
    with pytest.raises(TakenElsewhere):
        bus(CommandTakeSeat(code="A1", holder="bo"))

    taken = hall.get_by(Seat, code="A1")
    assert taken is not None and taken.holder == "ana"
