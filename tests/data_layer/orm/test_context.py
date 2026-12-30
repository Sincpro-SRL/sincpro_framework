"""The unit of work as a long process uses it: commit by batch, undo one group, lock a row,
and reach for SQLAlchemy whole when the criteria cannot say it.

These are the operations a reconciliation needs and a listing never does. What is pinned is
that each one is available only where it means something — a lock outside a unit of work
protects nothing, a session outside one does not exist — and that the provider decides the
engine.
"""

from datetime import UTC

import pytest
from sqlalchemy import func, select

from sincpro_framework import exceptions
from sincpro_framework.data_layer.orm import register_grain_translator
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.repository import Repository
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.database import Database
from sincpro_framework.data_layer.orm.sqlalchemy.services.field_paths import (
    GroupingColumn,
    Joins,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.sql_translator import (
    GRAIN_TRANSLATORS,
)
from sincpro_framework.ddd.criteria import (
    Condition,
    Criteria,
    Grain,
    GroupingLevel,
    Operator,
    Pagination,
)

from .models import ROW_COUNT, Note, Notes, Thing, Things, a_thing, mapper_registry


def titled(store, title: str) -> Notes:
    return store.search(Notes, Criteria(selection=Condition(field="title", value=title)))


def test_the_session_exists_only_inside_a_unit_of_work(store):
    with pytest.raises(exceptions.ProgrammingError, match="only inside context"):
        store.session

    with store.context() as repository:
        total = repository.session.execute(select(func.count()).select_from(Thing)).scalar()

    assert total == ROW_COUNT


def test_the_session_is_the_escape_hatch_for_what_the_criteria_cannot_say(store):
    """A join, a window, an aggregate over a projection: SQLAlchemy whole, same transaction."""
    with store.context() as repository:
        # Pyright sees the dataclass field; at runtime it is the instrumented column.
        size = Thing.size
        rows = repository.session.execute(
            select(size, func.count()).group_by(size).order_by(size)  # type: ignore[arg-type]
        ).all()

    assert [count for _, count in rows] == [5, 5, 5, 5, 5]


def test_a_commit_in_the_middle_makes_the_first_half_durable(store):
    with pytest.raises(RuntimeError):
        with store.context() as repository:
            repository.save(Note(title="durable"))
            repository.commit()
            repository.save(Note(title="lost"))
            raise RuntimeError("after the checkpoint")

    assert len(titled(store, "durable")) == 1
    assert len(titled(store, "lost")) == 0


def test_a_savepoint_undoes_one_group_and_the_unit_of_work_goes_on(store):
    with store.context() as repository:
        repository.save(Note(title="kept"))
        try:
            with repository.savepoint():
                repository.save(Note(title="undone"))
                raise ValueError("this group does not reconcile")
        except ValueError:
            pass
        repository.save(Note(title="kept"))

    assert len(titled(store, "kept")) == 2
    assert len(titled(store, "undone")) == 0


def test_a_savepoint_opened_before_any_write_is_undone_with_its_unit_of_work(store):
    """The savepoint is the first statement the unit writes with: undoing the unit undoes what
    the savepoint released — it never committed on its own."""
    with pytest.raises(ValueError, match="the unit of work fails"):
        with store.context() as repository:
            titled(repository, "first")
            with repository.savepoint():
                repository.save(Note(title="released"))
            raise ValueError("the unit of work fails")

    assert len(titled(store, "released")) == 0


def test_flush_makes_a_write_visible_to_the_next_read_before_the_commit(store):
    with store.context() as repository:
        note = Note(title="flushed")
        repository.save(note)
        repository.flush()

        assert repository.session.get(Note, note.id) is not None


def test_a_lock_is_refused_outside_a_unit_of_work(store):
    with pytest.raises(exceptions.ProgrammingError, match="for_update needs a unit of work"):
        store.get(Thing, "th_0001", for_update=True)
    with pytest.raises(exceptions.ProgrammingError, match="for_update"):
        store.search(Things, for_update=True)


def test_a_lock_inside_a_unit_of_work_reads_the_same_rows(store):
    """SQLite has no `FOR UPDATE` and ignores it; what is pinned is that the call is legal
    and answers the same thing — the lock itself is a Postgres matter."""
    with store.context() as repository:
        one = repository.get(Thing, "th_0001", for_update=True, skip_locked=True)
        page = repository.search(
            Things, Criteria(pagination=Pagination(limit=3)), for_update=True
        )

    assert one is not None and one.thing_id == "th_0001"
    assert len(page) == 3


def test_fetch_all_hands_the_whole_set_to_the_in_memory_algebra(store):
    everything = store.fetch_all(Things, Criteria(pagination=Pagination(limit=4)))

    assert len(everything) == ROW_COUNT
    assert everything.count is not None and everything.count.exact
    assert everything.cursor is None
    assert not everything.is_partial
    assert everything.sum_by(lambda thing: thing.size) == sum(n % 5 for n in range(ROW_COUNT))
    assert everything.meta is not None and everything.meta.aggregate == "Thing"


def test_the_engine_options_are_the_providers(tmp_path):
    """Whatever `create_engine` takes passes through: the framework picks no pool."""
    database = Database(f"sqlite:///{tmp_path}/tuned.sqlite3", pool_pre_ping=True)

    assert database.engine.pool._pre_ping is True


def test_a_provider_registers_the_grain_translation_for_its_engine():
    def by_hand(column, grain):
        return func.my_trunc(column, grain)

    register_grain_translator("acmedb", by_hand)
    try:
        rendered = str(
            GroupingColumn.of(
                Joins(Thing), GroupingLevel(field="made_at", grain=Grain.MONTH), "acmedb", UTC
            ).key
        )
        assert "my_trunc" in rendered
    finally:
        del GRAIN_TRANSLATORS["acmedb"]

    with pytest.raises(exceptions.ProgrammingError, match="register_grain_translator"):
        GroupingColumn.of(
            Joins(Thing), GroupingLevel(field="made_at", grain=Grain.MONTH), "acmedb", UTC
        ).key
    assert Operator.GT in Operator


# threads -------------------------------------------------------------------------------------
def _on_a_file(tmp_path) -> Repository:
    """A store on a file database: SQLite in memory is another database per thread."""
    database = Database(f"sqlite:///{tmp_path / 'units.db'}")
    mapper_registry.metadata.create_all(database.engine)
    return Repository(database)


def test_a_thread_handed_the_context_runs_outside_the_unit_of_work_its_creator_opened(
    tmp_path,
):
    """The unit of work is the thread's that opened it: a worker handed the context opens its
    own transaction — one session is never used by two threads — so it does not see what the
    block wrote and has not committed. (A file database: SQLite in memory is another database per
    thread.)"""
    from sincpro_framework.context import ContextExecutor

    store = _on_a_file(tmp_path)
    written = a_thing(ROW_COUNT + 11)
    with store.context() as unit:
        unit.save(written)
        assert unit.get(Things, written.thing_id) is not None
        with ContextExecutor(max_workers=1) as pool:
            seen = pool.submit(lambda: store.get(Things, written.thing_id)).result()
    assert seen is None
    assert store.get(Things, written.thing_id) is not None


def test_work_handed_on_inside_a_block_never_joins_it_once_it_ended(tmp_path):
    """Submitted inside a block and run after it, on the same pooled thread: the block ended, so
    the work opens a unit of work of its own and its write is committed — never written into a
    session nobody commits."""
    from sincpro_framework.context import ContextExecutor

    store = _on_a_file(tmp_path)
    first, late = a_thing(ROW_COUNT + 21), a_thing(ROW_COUNT + 22)
    with ContextExecutor(max_workers=1) as pool:

        def opening():
            with store.context() as unit:
                unit.save(first)
                return pool.submit(lambda: store.save(late))

        pool.submit(opening).result().result()
    assert store.get(Things, first.thing_id) is not None
    assert store.get(Things, late.thing_id) is not None


# after the block -----------------------------------------------------------------------------
def test_what_a_finished_unit_of_work_handed_out_writes_in_one_of_its_own(tmp_path):
    """The repository `context()` handed its block, kept and used after it: nobody commits that
    session any more, so a write in it would be lost and nobody would say so. It goes on as the
    repository it came from, alone or in a block of its own."""
    store = _on_a_file(tmp_path)
    alone, in_a_block = a_thing(ROW_COUNT + 31), a_thing(ROW_COUNT + 32)
    with store.context() as unit:
        assert unit.get(Things, alone.thing_id) is None

    unit.save(alone)
    with unit.context() as another:
        another.save(in_a_block)

    assert store.get(Things, alone.thing_id) is not None
    assert store.get(Things, in_a_block.thing_id) is not None


def test_a_narrowed_view_of_a_finished_unit_of_work_is_still_narrowed_and_writes(tmp_path):
    store = _on_a_file(tmp_path)
    small, large = a_thing(ROW_COUNT + 41), a_thing(ROW_COUNT + 42)
    small.size, large.size = 1, 900
    with store.context() as unit:
        only_small = unit.narrowed(Criteria(selection=Condition(field="size", value=1)))

    only_small.save(small)
    with pytest.raises(exceptions.ProgrammingError, match="lies outside"):
        only_small.save(large)

    assert store.pluck(Thing, "thing_id") == [small.thing_id]


def test_what_belongs_to_a_unit_of_work_is_refused_once_it_ended(tmp_path):
    """A callback registered on a commit that already happened would never run."""
    with _on_a_file(tmp_path).context() as unit:
        pass

    with pytest.raises(exceptions.ProgrammingError, match="belongs to a unit of work"):
        unit.after_commit(lambda: None)
    with pytest.raises(exceptions.ProgrammingError, match="only inside context"):
        unit.session
