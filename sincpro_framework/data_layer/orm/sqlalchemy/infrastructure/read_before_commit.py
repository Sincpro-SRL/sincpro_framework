"""A record handed back after its unit of work answers every column it maps — a `computed(sql=…)`
field and a field stored in an extension's slot included.

    with store.context() as unit:
        unit.save(bill)
    bill.balance            ->  Decimal("60"), read before the commit

**Why.** A flush expires what it cannot know without asking the database: an expression mapped
as a column, and a value the engine generated without handing it back. A savepoint undone expires
every record it changed. SQLAlchemy reads such a column again on its next access, through the
record's session; once the session closed there is none, and the access raises
`DetachedInstanceError`. A use case answers what it saved after its unit of work closed, so an
`Edit` of an entity with a computed field failed at its answer.

**How.** Each flush notes what it wrote, and a savepoint undone what it had changed. Before each
commit, what is still pending is flushed — the commit's own flush would expire it again — and the
columns left expired on what was noted are read in one statement per mapper and per thousand
records, by primary key: the values the transaction is about to commit, read while the session can
still read. An `after_commit` callback reads them too, where the session can no longer run a
statement. A write past the aggregate — an upsert, a write by criteria — reads at once what it left
old on the records in hand (`read_now`): the block goes on with them.

**What it costs.** No statement for a record with nothing left expired — a flush leaves nothing on
one that maps no expression and whose columns the engine handed back. One SELECT per mapper per
thousand records otherwise; a hundred thousand `Bill` inserted and read back, measured on SQLite,
spend under two seconds here.
"""

from collections.abc import Collection, Iterable
from itertools import batched
from typing import Any

from sqlalchemy import event, select, tuple_
from sqlalchemy.orm import Mapper, Session, attributes, load_only, sessionmaker
from sqlalchemy.orm.state import InstanceState

from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.flushing import noted

WRITTEN = "sincpro_written"
"""The key of `session.info` under which a transaction notes what may be left expired: what its
flushes wrote, and what its savepoints undid."""

CHUNK = 1000
"""Records read per statement: under the bound parameters every engine accepts."""


def _written(session: Session, _context: Any) -> None:
    """The `after_flush` hook: what this flush wrote, noted for the commit. A record the flush
    left alone is noted too — nothing expired on it, so the commit reads nothing for it."""
    records = noted(session, WRITTEN)
    records.update(attributes.instance_state(one) for one in (*session.new, *session.dirty))


def _savepoint_undone(session: Session) -> None:
    """The `after_rollback` hook, which runs before SQLAlchemy expires: what a savepoint changed
    and no flush wrote, about to be expired with what one did."""
    if session.in_nested_transaction():
        noted(session, WRITTEN).update(
            attributes.instance_state(one) for one in session.dirty
        )


def _expired_by_mapper(
    session: Session, states: Iterable[InstanceState[Any]]
) -> dict[Mapper[Any], tuple[set[str], list[tuple[Any, ...]]]]:
    """The records still held by `session` with a column left to read: per mapper, the columns
    expired on any of them and the primary key of each.

        a new Bill and an edited one, balance expired   ->  {Bill: ({"balance"}, [(id1,), (id2,)])}

    A record deleted, detached or collected meanwhile is skipped: nobody reads it here.
    """
    found: dict[Mapper[Any], tuple[set[str], list[tuple[Any, ...]]]] = {}
    for state in states:
        identity = state.identity
        if (
            identity is None
            or not state.expired_attributes
            or state.session_id != session.hash_key
            or state.deleted
            or state.obj() is None
        ):
            continue
        expired, identities = found.setdefault(state.mapper, (set(), []))
        expired.update(state.expired_attributes)
        identities.append(identity)
    return found


def _read_again(
    session: Session,
    mapper: Mapper[Any],
    expired: set[str],
    identities: list[tuple[Any, ...]],
) -> None:
    """The `expired` columns of the records of `mapper` named by `identities`, read by primary
    key into the records the session holds.

        Bill ×1 500, balance expired   ->  SELECT bill.total - bill.paid, bill.id … WHERE id IN (…1 000)
                                           SELECT … WHERE id IN (…500)

    A record already in the session is filled where a column of it is unloaded, and nothing it
    holds is overwritten: the loading SQLAlchemy does for any row it already has. Each attribute
    is asked of the class itself, which answers an inherited one as its own.
    """
    entity = mapper.class_
    keys = [attribute.key for attribute in mapper.column_attrs if attribute.key in expired]
    if not keys:
        return
    primary = [
        getattr(entity, mapper.get_property_by_column(column).key)
        for column in mapper.primary_key
    ]
    single = len(primary) == 1
    key = primary[0] if single else tuple_(*primary)
    only = load_only(*(getattr(entity, name) for name in keys))
    for chunk in batched(identities, CHUNK):
        ids = [identity[0] for identity in chunk] if single else list(chunk)
        session.execute(select(entity).where(key.in_(ids)).options(only)).all()


def _read_expired(session: Session, states: Iterable[InstanceState[Any]]) -> None:
    """What is left expired on some records, read in chunks (`_read_again`); nothing expired is no
    statement.

    Context: the mappers go in the order of their names. The notes are weak and have none of
    their own, and the same work runs the same statements in the same order every time.
    """
    found = _expired_by_mapper(session, states)
    for mapper in sorted(found, key=lambda one: str(one.class_)):
        _read_again(session, mapper, *found[mapper])


def read_now(session: Session, records: Iterable[Any], names: Collection[str]) -> None:
    """These columns of the records in hand, and any other left expired on them, as their rows are
    now: a statement wrote the rows and not the records.

        update_all set paid on the 3 orders in hand; balance is computed from it
        read_now(session, orders, ["balance"])   ->  None; one SELECT, each balance as it is now
        read_now(session, orders, [])            ->  None; no statement when nothing was expired

    A change of theirs never saved is let go of under those names, and stays under any other. A
    record the statement deleted, or one never stored, is left as it is.
    """
    stored = [state for state in map(attributes.instance_state, records) if state.persistent]
    if names:
        for state in stored:
            session.expire(state.obj(), names)
    _read_expired(session, stored)


def _read_before_commit(session: Session) -> None:
    """The `before_commit` hook: the last flush, then what was left expired read again.

    What is pending is flushed now — nothing when the session is clean — so the commit's own flush
    has nothing left to expire.
    """
    session.flush()
    _read_expired(session, session.info.pop(WRITTEN, ()))


def read_before_commit(sessions: sessionmaker[Session]) -> None:
    """Every session of `sessions` reads, before it commits, what its flushes and its undone
    savepoints left expired.

        open_session = sessionmaker(bind=engine)
        read_before_commit(open_session)
        with open_session() as session:
            session.add(bill); session.commit()
        bill.balance        ->  answered, the session closed

    Registered after the in-place watch, whose `before_commit` marks a value changed inside, for
    the flush here to write it; and after `read_after_rollback`, which marks it on a rollback.
    """
    event.listen(sessions, "after_flush", _written)
    event.listen(sessions, "after_rollback", _savepoint_undone)
    event.listen(sessions, "before_commit", _read_before_commit)
