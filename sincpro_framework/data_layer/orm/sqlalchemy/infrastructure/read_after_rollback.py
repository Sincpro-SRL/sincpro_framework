"""A record in hand answers after its unit of work was undone, as it was when the unit first had
it.

    with repository.context() as unit:
        order = unit.get(Order, order_id)                 # total 100, version 4
        order.total = 120
        try:
            unit.save(order)                              # somebody saved it meanwhile
        except exceptions.StaleAggregate as error:
            raise OrderChanged(order.number) from error   # read here, and by whoever catches it
    order.total, order.version        ->  (100, 4)

    order.total = 120                                     # changed outside any unit of work
    repository.save(order)            ->  StaleAggregate
    order.total, order.version        ->  (120, 4), as it was handed over: still to be saved

**Why.** A rollback expires every record of its session, and SQLAlchemy reads each one again on its
next access, through that session. A session whose write was refused runs nothing more, and it
closes with the block: `order.number`, read by the `except` that was telling which order it was,
raised `PendingRollbackError` or `DetachedInstanceError` — on a database, and never in a test over
`MemoryRepository`, which puts back what a block touched.

**How.** A snapshot of each record is taken before the transaction moves it: one handed over, as a
write receives it — before the cascade, a hook or the stamping touch it (`remember`) —; any other,
before the first flush that writes it, or as the rollback begins, before SQLAlchemy expires it.
What was undone is put back from it: at once when a flush was refused, and again when the session
closed. A commit lets go of the snapshots.

    read here       its columns as they were read; what the block changed, assigned to a relation
                    or recorded on it is undone with the block
    handed over     as the caller had it, what it had changed still to be written
    new             as the caller had it, never stored: version 0

A savepoint that fails is SQLAlchemy's own: the session goes on, and reads again what it expired —
the records it wrote itself; only what was new in it is new again. A statement inside it, an
`upsert` or an `update_all`, wrote rows past the records: every record of that class is expired
with them (`in_hand`). So is a session somebody opened by hand and rolled back to go on with.

**What it costs.** Nothing for a read. A copy of the record's columns for each record a transaction
writes, held on the record until the transaction ends.
"""

from collections.abc import Iterable
from copy import deepcopy
from typing import Any, NamedTuple

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session, SessionTransaction, attributes, sessionmaker
from sqlalchemy.orm.base import NO_VALUE
from sqlalchemy.orm.state import InstanceState

from sincpro_framework.data_layer.orm.sqlalchemy.domain.relations import Held, HeldRelations
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.flushing import (
    goes_out,
    noted,
)
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.in_place_changes import (
    IN_PLACE,
    Copies,
    as_copied,
    changed_in_place,
    copies_of,
    copy_values,
)
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.read_before_commit import (
    WRITTEN,
)
from sincpro_framework.ddd.entity.entity import RECORDED

SNAPSHOT = "_sincpro_snapshot"
"""Where a record stores its snapshot, beside its columns: it lives and dies with the record. On
its state, which the session holds, an order and the line that points back at it would hold each
other until the commit, and an import every one it ever wrote."""
REMEMBERED = "sincpro_remembered"
"""The records of a session that have a snapshot in the transaction in play."""
WRITTEN_PAST = "sincpro_written_past"
"""The classes whose rows a statement wrote inside a savepoint, past the records of the session."""


class RecordSnapshot(NamedTuple):
    """A record as its unit of work first had it. What each value means is worked out when it is
    put back: a snapshot is taken for every write, and used by the ones that fail."""

    columns: dict[str, Any]
    """The value of each column."""
    replaced: dict[str, Any]
    """What a column set since the record was read held then: `NO_VALUE` where nothing was read."""
    relations: list[tuple[str, Any, Held | None, frozenset[Any]]]
    """Each relation it held: its value, how it came to hold it, and what its last reading held."""
    events: tuple[Any, ...]
    """What it had recorded."""
    copies: Copies
    """What tells a value changed inside since it was read."""
    given: Copies
    """What tells one changed inside since the caller handed the record over."""
    handed_over: bool
    """Whether the caller had it before the unit of work did; otherwise the unit read it."""


def _take(session: Session, state: InstanceState[Any], handed_over: bool) -> None:
    """The snapshot of a record, unless this transaction has one already."""
    remembered = noted(session, REMEMBERED)
    if state in remembered:
        return
    remembered.add(state)
    values, held = state.dict, HeldRelations(state.obj())
    values[SNAPSHOT] = RecordSnapshot(
        columns={key: values[key] for key in state.manager if key in values},
        replaced=dict(state.committed_state),
        relations=[
            (name, held.value(name), held.held(name), held.read_before(name))
            for name in held.names()
        ],
        events=tuple(values.get(RECORDED, ())),
        copies=state.info.get(IN_PLACE, {}),
        given=copies_of(state) if handed_over else {},
        handed_over=handed_over,
    )


def _attached(session: Session, record: Any) -> None:
    """The `detached_to_persistent` hook: a record of the caller, put in the session by hand."""
    _take(session, attributes.instance_state(record), handed_over=True)


def remember(session: Session, record: Any) -> None:
    """A record a write receives, as its caller had it — before the cascade, a hook or the
    stamping touch it. Nothing for one this session read: undone, it is as it was read.

        order = Order(number="A-1")        # new, or read by a session that closed
        remember(session, order)           ->  None; undone, the order is like this again
    """
    state = inspect(record, raiseerr=False)
    if state is not None and state.session_id != session.hash_key:
        _take(session, state, handed_over=True)


def _remember_each(session: Session, records: Iterable[Any]) -> None:
    """The records of a session, as they are: a new one is the caller's, any other it read."""
    for record in records:
        state = attributes.instance_state(record)
        _take(session, state, handed_over=state.key is None)


def in_hand(session: Session, model: type) -> list[Any]:
    """The records of a class a unit of work holds, remembered as they are, for a statement that is
    about to write their rows.

        unit.get(Seat, "a1"); in_hand(session, Seat)      ->  [seat a1]

    Undone with the block, they answer as they did. Undone with a savepoint, the ones held then are
    read again: what a statement wrote on them, and what was read after it, is not there any more.
    """
    records = [one for one in session if isinstance(one, model)]
    _remember_each(session, records)
    if session.in_nested_transaction():
        session.info.setdefault(WRITTEN_PAST, set()).add(model)
    return records


def _before_flush(session: Session, _context: Any, _instances: Any) -> None:
    """What this flush writes, before the stamping, the version and the engine move it."""
    writes = (*session.new, *session.dirty, *session.deleted)
    _remember_each(session, (one for one in writes if goes_out(session, one)))


def _before_expiring(session: Session) -> None:
    """The `after_rollback` hook, which runs before SQLAlchemy expires: every record of the
    session — of a savepoint, only what it changed, the rest is not expired. A value changed
    inside that no flush reached is told apart now, from its copy."""
    changed_in_place(session)
    _remember_each(session, session.dirty if session.in_nested_transaction() else session)


def _put_back(state: InstanceState[Any], still_to_write: bool) -> None:
    """The record as its snapshot holds it.

        read here with total=100, set to 120 before the flush   ->  100
        handed over like that                                   ->  120, over the 100 it was read with
        Order(total=120), never stored                          ->  120, over nothing

    1. Each column as it was read — what the block, or a hook, changed inside it undone too —; on
       a record handed over, what the caller had set over it, marked to be written by a later
       `save` when `still_to_write`.
    2. The relations it held: of a record read here only the ones that were read, for one the
       block assigned is asked for again.
    3. What the caller had recorded: nothing, on a record read here.
    Final: what tells a value changed inside since it was read.

    A record nobody holds any more is nobody's, and one that another session wrote since is that
    one's: its snapshot is gone. A snapshot may be put back twice, once in the block a refused
    write leaves open: what it holds is never handed over to change.
    """
    record = state.obj()
    snapshot: RecordSnapshot | None = state.dict.get(SNAPSHOT)
    if record is None or snapshot is None:
        return
    set_value = attributes.set_attribute if still_to_write else attributes.set_committed_value
    copies = snapshot.given if snapshot.handed_over else snapshot.copies
    for key, value in snapshot.columns.items():
        had = as_copied(state, key, value, copies)
        if key not in snapshot.replaced:
            attributes.set_committed_value(record, key, had)
            continue
        read = snapshot.replaced[key]
        if read is not NO_VALUE:
            own = deepcopy(read) if key in snapshot.copies else read
            attributes.set_committed_value(record, key, own)
        if snapshot.handed_over:
            set_value(record, key, had)
    relations = HeldRelations(record)
    relations.forget()
    for name, value, how, read_before in snapshot.relations:
        if how is not None and (snapshot.handed_over or how in (Held.WHOLE, Held.CUT)):
            relations.hold(name, value, how, read_before)
    state.dict.pop(RECORDED, None)
    if not snapshot.handed_over:
        copy_values(state)
        return
    if snapshot.events:
        state.dict[RECORDED] = list(snapshot.events)
    state.info[IN_PLACE] = {
        key: (state.dict.get(key), copied) for key, (_, copied) in snapshot.copies.items()
    }


def _undone(session: Session, previous: SessionTransaction) -> None:
    """The `after_soft_rollback` hook, once SQLAlchemy expired what it had.

    1. A record whose insert was undone is new again, of a savepoint too: it is no longer the
       session's, and what the flush gave it — a version — would say it is stored.
    2. A savepoint: the session goes on, and reads the rest again — with it, every record of a
       class whose rows a statement wrote inside it.
    3. The transaction itself: left expired, for whoever goes on with the session by hand;
       `Database.session` puts its records back once it closed.
    Final: a flush was refused — the records answer at once, in the block that is still open.
    Nothing is marked changed, so the rollback that follows finds the session clean.
    """
    remembered = noted(session, REMEMBERED)
    for state in [one for one in remembered if one.key is None]:
        _put_back(state, still_to_write=True)
        remembered.discard(state)
    if previous.nested:
        written_past = tuple(session.info.pop(WRITTEN_PAST, ()))
        for record in [one for one in session if isinstance(one, written_past)]:
            session.expire(record)
            noted(session, WRITTEN).add(attributes.instance_state(record))
        return
    if session.in_nested_transaction():
        return
    if previous.parent is None:
        session.expire_all()
        return
    for state in remembered:
        _put_back(state, still_to_write=False)


def _committed(session: Session) -> None:
    """What was written stands: the snapshots are let go of. A savepoint's commit is not one."""
    if session.in_nested_transaction():
        return
    session.info.pop(WRITTEN_PAST, None)
    if session.info.get(REMEMBERED):
        for state in session.info.pop(REMEMBERED):
            state.dict.pop(SNAPSHOT, None)


def records_put_back(session: Session) -> None:
    """Every record of a session that closed without committing, as the session first had it.

        session.rollback(); session.close()
        records_put_back(session)       ->  None; order.total answers, and saves again

    Nothing after a commit, which let go of the snapshots.
    """
    for state in session.info.pop(REMEMBERED, ()):
        _put_back(state, still_to_write=True)
        state.dict.pop(SNAPSHOT, None)


def read_after_rollback(sessions: sessionmaker[Session]) -> None:
    """Every session of `sessions` leaves its records readable when it is undone.

        open_session = sessionmaker(bind=engine)
        read_after_rollback(open_session)      ->  None

    Registered after the in-place watch, which marks a value changed inside, and before the
    stamping, whose `updated_at` is one of the things a rollback undoes.
    """
    event.listen(sessions, "detached_to_persistent", _attached)
    event.listen(sessions, "before_flush", _before_flush)
    event.listen(sessions, "after_rollback", _before_expiring)
    event.listen(sessions, "after_soft_rollback", _undone)
    event.listen(sessions, "after_commit", _committed)
