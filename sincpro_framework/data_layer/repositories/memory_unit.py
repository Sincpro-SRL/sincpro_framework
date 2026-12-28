"""The unit of work of `MemoryRepository`: what a block read and wrote, put back when it raises, and
the rows it claims until it ends.

    with repository.context() as unit:
        invoice = unit.get(Invoice, invoice_id, for_update=True)    claimed until the block ends
        invoice.pay()
        unit.save(invoice)
        unit.after_commit(lambda: notify(invoice))
    an exception inside                →  every record it touched as it was before the block

It honours the promises of the database's unit of work that a Feature can see, so a Feature tested
here behaves as it does on Postgres:

- **Everything or nothing.** What each record was is remembered the first time the block is handed
  it or writes it; a block that raises puts every one back, and what it added is gone. A record of
  the caller's — new, or a copy — is left as it was given: a version raised, a moment stamped, an
  event recorded are those of a write that never was.
- **What is written is what was saved.** What a block changed after its last save, or never saved,
  is put back when it ends, and a warning names the class.
- **A save writes an aggregate.** The records it holds in a list or a collection are its parts and
  go with it; another aggregate it points at (`invoice.customer`), held here by itself, is written
  by its own save.
- **A row claimed is held.** `for_update` takes the record until the block ends — another block,
  on another thread, waits; `skip_locked` passes over it; `nowait` refuses at once (`TimedOut`).
- **Nesting joins.** A `context()` inside another is the same unit.
- **What another wrote stands.** A record the block only read, and another block wrote since —
  saved, replaced or deleted —, is left as that block wrote it; one another block claimed is left
  for it to settle.

What it does not promise is isolation: one block sees what another wrote before it commits — the
store is one dict. A test of a race claims its rows, as production does. Nor does a refused write
end the block: on a database it undoes the unit whole, and what may be refused goes in a
`savepoint()`, which this store does not have.
"""

import threading
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from sincpro_framework.common.changes import can_change_inside, differs
from sincpro_framework.data_layer import exceptions
from sincpro_framework.ddd.entity.entity import RECORDED, Entity
from sincpro_framework.ddd.entity.entity_collection import EntityCollection, identity_of
from sincpro_framework.ddd.events.mixins.change_tracking import BASELINE
from sincpro_framework.ddd.metamodel import model_of
from sincpro_framework.sincpro_logger import logger

WAIT_FOR_A_ROW = 30.0
"""Seconds a claim waits for another block's row before it gives up — a test that hangs on a
lock nobody releases fails instead."""

CONTAINERS = (list, dict, tuple, set, frozenset, EntityCollection, Mapping)
"""What records may be in, the ones told apart by their class before the one that is asked."""

type Key = tuple[type, Any]
type Stored = dict[type, dict[Any, Any]]
"""What a repository in memory holds, by class and identity."""


def key_of(record: Any) -> Key:
    """What the store holds a record under: its class and its identity."""
    return type(record), identity_of(record)


def held_by_itself(stored: Stored, record: Any) -> bool:
    """Whether the store holds this very record under a key of its own."""
    return stored.get(type(record), {}).get(identity_of(record)) is record


@lru_cache(maxsize=None)
def _slots(kind: type) -> tuple[str, ...]:
    """The attributes a class holds in slots, outside the `__dict__` of its records."""
    return tuple(
        name
        for one in kind.__mro__
        for name in vars(one).get("__slots__", ())
        if not name.startswith("__")
    )


def attributes_of(record: Any) -> dict[str, Any]:
    """Every attribute of a record, but for what the framework notes on it: the events it recorded,
    and the baseline its changes are told from."""
    attributes = dict(getattr(record, "__dict__", {}))
    attributes.pop(RECORDED, None)
    attributes.pop(BASELINE, None)
    for name in _slots(type(record)):
        if hasattr(record, name):
            attributes[name] = getattr(record, name)
    return attributes


def records_in(values: Iterable[Any]) -> Iterator[tuple[Any, bool]]:
    """Each record among some values, at any depth of the lists, mappings and collections they are
    in, and whether it is one of several.

        records_in([customer, 500, "F-1"])      ->  (customer, False)
        records_in([[line_1, line_2]])          ->  (line_1, True), (line_2, True)
        records_in([{"customer": customer}])    ->  (customer, False)

    What a record holds in turn is not looked into: it is that record's. Nor is a value nothing can
    change inside, which holds none.
    """
    pending = [(value, False) for value in values if can_change_inside(value)]
    seen: set[int] = set()
    while pending:
        value, one_of_several = pending.pop()
        if isinstance(value, Entity):
            yield value, one_of_several
        elif isinstance(value, CONTAINERS) and id(value) not in seen:
            seen.add(id(value))
            several = one_of_several or not isinstance(value, Mapping)
            held = value.values() if isinstance(value, Mapping) else value
            pending.extend((one, several) for one in held if can_change_inside(one))


class RecordSnapshot:
    """A record and what it was at one moment, given back to the same object: whoever holds the
    record sees it too.

        was = RecordSnapshot(invoice)           total 500, tags ["new"], customer acme
        invoice.total = 900; invoice.tags.append("urgent"); invoice.customer.name = "other"
        was.put_back()   ->  True; total 500, tags ["new"], customer acme — the same object, whose
                             name is not the invoice's to put back

    A value that can change inside is copied; a record among the values is itself, never a copy.
    """

    __slots__ = ("record", "values", "records", "events", "baseline")

    record: Any
    values: dict[str, Any]
    """Every attribute it had, by name."""
    records: list[tuple[Any, bool]]
    """Each record it held, and whether it was one of several: a part of it."""
    events: list[Any]
    """What it had recorded."""
    baseline: Any
    """What its changes were told from, on a record that tracks them."""

    def __init__(self, record: Any) -> None:
        """Takes it: every attribute, with a copy of the ones that can change inside."""
        attributes = attributes_of(record)
        self.record = record
        self.records = list(records_in(attributes.values()))
        self.values = self._copied(attributes)
        notes = getattr(record, "__dict__", {})
        self.events = list(notes.get(RECORDED, ()))
        self.baseline = notes.get(BASELINE)

    def _copied(self, attributes: dict[str, Any]) -> dict[str, Any]:
        """The attributes, with a copy of each one that can change inside — the records among
        them, themselves."""
        themselves: dict[int, Any] = {id(one): one for one, _ in self.records}
        return {
            name: deepcopy(value, themselves) if can_change_inside(value) else value
            for name, value in attributes.items()
        }

    def _note(self, name: str, value: Any) -> None:
        """Sets what the framework notes on the record, or takes it away when there is nothing."""
        notes = getattr(self.record, "__dict__", {})
        notes.pop(name, None)
        if value:
            notes[name] = value

    def settling(self, names: Collection[str]) -> "RecordSnapshot":
        """This snapshot with what the record holds now under `names` alone: the values a write by
        criteria sets. Whatever else changed on the record is still to be saved."""
        now = RecordSnapshot(self.record)
        written = {name: value for name, value in now.values.items() if name in names}
        now.values = self.values | written
        now.records = list(records_in(now.values.values()))
        return now

    def _is_another(self, now: dict[str, Any]) -> bool:
        """Whether a value is no longer the one it was: assigned, changed inside, or gone. A record
        is the same only when it is the same object. A field computed when the record is read is
        the store's to set, never a change of the record's."""
        computed = model_of(type(self.record)).computed
        return any(
            name not in now
            or (
                now[name] is not value
                and name not in computed
                and (isinstance(value, Entity) or differs(now[name], value))
            )
            for name, value in self.values.items()
        )

    def put_back(self) -> bool:
        """The record as it was, and whether anything of it had changed.

        1. Nothing had: it is left alone, with whatever was worked out from its values since.
        2. Every value as it was — a copy again, for the record may change and be put back twice —,
           written past what the class does on an assignment.
        3. What the record did not have then — a `cached_property` worked out from values it no
           longer has — gone.
        Final: its next change told from what it was. The events it recorded stay until somebody
        takes them, as on the engine.
        """
        now = attributes_of(self.record)
        if not self._is_another(now):
            return False
        slots = _slots(type(self.record))
        own = getattr(self.record, "__dict__", {})
        for name, value in self._copied(self.values).items():
            if name in slots:
                object.__setattr__(self.record, name, value)
            else:
                own[name] = value
        for name in now.keys() - self.values.keys():
            own.pop(name, None)
        self._note(BASELINE, self.baseline)
        return True

    def give_back(self) -> None:
        """The record as it was, its events too: the write, or the block, never was."""
        self.put_back()
        self._note(BASELINE, self.baseline)
        self._note(RECORDED, list(self.events))


def written_with(record: Any, stored: Stored) -> list[RecordSnapshot]:
    """What one save of `record` writes, as it is now: it, and its parts down to the last level.

    written_with(invoice, stored)   ->  invoice, line 1, line 2 — never invoice.customer, held
                                        by the store on its own: its own save writes it
    """
    written, seen = [RecordSnapshot(record)], {id(record)}
    for snapshot in written:  # grows as each one says which records it holds
        for one, one_of_several in snapshot.records:
            another_aggregate = held_by_itself(stored, one) and not one_of_several
            if id(one) not in seen and not another_aggregate:
                seen.add(id(one))
                written.append(RecordSnapshot(one))
    return written


@dataclass(frozen=True)
class AggregateSnapshot:
    """What the store held under one key at one moment."""

    record: Any
    """The record, or `None` when there was none."""
    last_write: int
    """The sequence number of the write that left it so."""
    records: list[RecordSnapshot]
    """It and its parts, as they were."""


@dataclass
class MemoryUnit:
    """One block of `context()`: what the records it reached were before it, what it left them
    written as, the rows it holds and what waits for its end."""

    stored: Stored
    """What the repository holds, this block's writes included."""
    last_write: dict[Key, int]
    """The sequence number of each record's last write, whoever wrote it."""
    row_locks: "RowLocks"
    thread: int = field(default_factory=threading.get_ident)
    """The thread that opened the block — the only one that joins it."""
    ended: bool = False
    """Whether the block ended — a copy of the context may still carry it."""
    reached: dict[Key, AggregateSnapshot] = field(default_factory=dict)
    """What the store held under each key when the block first reached it."""
    written: dict[Key, AggregateSnapshot] = field(default_factory=dict)
    """What the block last wrote under each key, the latest at the end."""
    given: dict[int, RecordSnapshot] = field(default_factory=dict)
    """The records of the caller's the block wrote, by object, as they were first given."""
    claimed: set[Key] = field(default_factory=set)
    waited: int = 0
    """How many rows it waited for another block to let go of: what it read before may have changed
    since."""
    after_commit: list[Callable[[], Any]] = field(default_factory=list)
    references: list[Any] = field(default_factory=list)
    """What its writes pointed at, taken under the filters of each write — judged when it
    commits, as a deferred foreign key is."""
    after_rollback: list[Callable[[], Any]] = field(default_factory=list)

    def reach(self, key: Key) -> None:
        """What the store holds under `key`, remembered as it is now the first time the block
        reaches it — and each record it holds that the store holds by itself, under its own key,
        for the block can change that one too.

        Context: the sequence number of the last write is read before the record is, so a write
        another block makes in between shows.
        """
        pending = [key]
        while pending:
            key = pending.pop()
            if key in self.reached:
                continue
            last_write = self.last_write.get(key, 0)
            record = self.stored.get(key[0], {}).get(key[1])
            records = [] if record is None else written_with(record, self.stored)
            self.reached[key] = AggregateSnapshot(record, last_write, records)
            pending.extend(
                key_of(one)
                for snapshot in records
                for one, _ in snapshot.records
                if held_by_itself(self.stored, one)
            )

    def give(self, snapshot: RecordSnapshot) -> None:
        """A record one of its writes received, before a hook, the stamping or the write touch it:
        the store's remembered as it holds it, the caller's as it is given."""
        if held_by_itself(self.stored, snapshot.record):
            self.reach(key_of(snapshot.record))
        else:
            self.given.setdefault(id(snapshot.record), snapshot)

    def wrote(self, key: Key, record: Any, only: Collection[str] | None = None) -> None:
        """The block wrote `record` under `key` — `None`, it took away what was there; `only` these
        values of it, by criteria. What it and its parts are now is what they are put back to when
        they change and are not saved again."""
        if record is None:
            records = []
        elif only is None:
            records = written_with(record, self.stored)
        else:
            known = self.written.get(key) or self.reached[key]
            records = [
                one.settling(only) if one.record is record else one for one in known.records
            ]
        self.written.pop(key, None)
        self.written[key] = AggregateSnapshot(record, self.last_write[key], records)

    def takes_the_place(self, record: Any, key: Key, of: Key) -> None:
        """`record` is to be held under `key` in the place of the one under `of`: the same record,
        of a class that extends its own. What that one was last written as, or first reached, is
        what this one was: a change nobody saved is still to be saved."""
        known = self.written.get(of) or self.reached[of]
        itself, *parts = known.records
        snapshot = RecordSnapshot(record)
        snapshot.values = snapshot.values | itself.values
        self.written[key] = AggregateSnapshot(record, known.last_write, [snapshot, *parts])

    def waited_for(self, key: Key) -> None:
        """Another block let go of this row, and may have written it: what this one knew of the
        record is old, and is remembered again when it is next read. One it wrote stays."""
        self.waited += 1
        if key not in self.written:
            self.reached.pop(key, None)

    def is_of_another(self, key: Key) -> bool:
        """Whether another block — on another thread, in a transaction of its own — has the last
        word on a record: it saved, replaced or deleted it since this one last wrote it, or first
        reached it when it only read it; or holds the row this one only read, and may be changing
        it. What that block does with it stands, however this one ends."""
        known = self.written.get(key) or self.reached[key]
        if self.last_write.get(key, 0) != known.last_write:
            return True
        return key not in self.written and self.row_locks.holder(key) not in (None, self)

    def undo(self) -> None:
        """Nothing of the block was: every record as it was before it, or as it was given.

            F-1 held with total 500; the block set total = 900 on it, or saved a copy over it
            unit.undo()     ->  None; the store holds the object it held, its total 500
            F-9 added by the block   ->  gone

        1. The records of the caller's, as they were given.
        2. The records the block reached and nobody else has the last word on, as they were.
        Final: each key holds what it held, and its last write is the one it was.
        """
        for given in self.given.values():
            given.give_back()
        for key, was in self.reached.items():
            if self.is_of_another(key):
                continue
            for one in was.records:
                one.give_back()
            held = self.stored.setdefault(key[0], {})
            if was.record is None:
                held.pop(key[1], None)
            else:
                held[key[1]] = was.record
            self.last_write[key] = was.last_write

    def discard_unsaved(self) -> None:
        """What the block changed after its last save, or never saved, put back as it was written,
        and named — what the commit of a database leaves unwritten.

        1. What each record has to be: as the block last wrote it, whatever aggregate it went
           with, or as it was first reached. One the block removed, or took out of its aggregate,
           is nobody's any more.
        2. Each one put back, but for those another block has the last word on.
        Final: the classes of the ones that had changed, in one warning.
        """
        only_reached = [
            (key, snapshot)
            for key, snapshot in self.reached.items()
            if key not in self.written
        ]
        expected = {
            id(one.record): (key, one)
            for key, snapshot in [*only_reached, *self.written.items()]
            for one in snapshot.records
        }
        changed = {
            type(one.record).__name__
            for key, one in expected.values()
            if not self.is_of_another(key) and one.put_back()
        }
        if changed:
            logger.warning(
                f"{', '.join(sorted(changed))} changed inside context() and was never saved; the "
                "change was discarded — save() writes an aggregate"
            )


def ran(callbacks: list[Callable[[], Any]], moment: str) -> None:
    """Each callback in turn; one that raises is logged and the others still run — what ended
    stands."""
    for callback in callbacks:
        try:
            callback()
        except Exception:  # noqa: BLE001 - the unit already ended
            logger.exception(f"an {moment} callback failed")


class RowLocks:
    """The rows each block holds, across the threads of the process."""

    def __init__(self) -> None:
        """No row held; one condition wakes every waiter when any row is let go of."""
        self._held: dict[Key, MemoryUnit] = {}
        self._changed = threading.Condition()

    def claim(self, unit: MemoryUnit, key: Key, skip_locked: bool, nowait: bool) -> bool:
        """Whether `unit` holds the row now: it waits for another block's, unless told to pass
        over it (`False`) or to refuse at once.

            locks.claim(unit_a, (Invoice, "F-1"), False, False)   ->  True, unit_a holds it
            locks.claim(unit_a, (Invoice, "F-1"), False, False)   ->  True, already its own
            locks.claim(unit_b, (Invoice, "F-1"), True, False)    ->  False, passed over
            locks.claim(unit_b, (Invoice, "F-1"), False, True)    ->  TimedOut, at once
            locks.claim(unit_b, (Invoice, "F-1"), False, False)   ->  True once unit_a ends

        1. While another unit holds the row:
           1.1 `skip_locked` — `False`, the row passed over;
           1.2 `nowait`, or waits that add up to `WAIT_FOR_A_ROW` seconds — `TimedOut`;
           1.3 otherwise wait to be woken, at most 0.05 s at a time.
        Final: the row held by `unit` and noted among its claims — `True` —, and the wait counted
        when there was one.
        """
        with self._changed:
            waited = 0.0
            while self._held.get(key) not in (None, unit):
                if skip_locked:
                    return False
                if nowait or waited >= WAIT_FOR_A_ROW:
                    raise exceptions.TimedOut(
                        f"{key[0].__name__} {key[1]} is held by another unit of work"
                    )
                self._changed.wait(0.05)
                waited += 0.05
            self._held[key] = unit
            unit.claimed.add(key)
            if waited:
                unit.waited_for(key)
            return True

    def holder(self, key: Key) -> MemoryUnit | None:
        """The block that holds a row, if any does."""
        return self._held.get(key)

    def claimed(
        self,
        unit: MemoryUnit,
        records: list[Any],
        limit: int,
        skip_locked: bool,
        nowait: bool,
    ) -> list[Any]:
        """The first `limit` records `unit` can hold, in their order, each held by it now — and no
        other row.

            six free seats, two of them held by unit_a
            locks.claimed(unit_b, seats, 1, True, False)   ->  [the third]; four, five, six free
        """
        held: list[Any] = []
        for one in records:
            if len(held) == limit:
                break
            if self.claim(unit, (type(one), identity_of(one)), skip_locked, nowait):
                held.append(one)
        return held

    def release(self, unit: MemoryUnit) -> None:
        """Every row `unit` holds let go, and every block waiting on one woken to try again —
        what the end of a transaction does to its row locks, commit or rollback alike.

            locks.release(unit_a)   ->  None; (Invoice, "F-1") free, unit_b's wait claims it

        A row another unit took over is left to that unit: only what `unit` still holds goes.
        """
        with self._changed:
            for key in unit.claimed:
                if self._held.get(key) is unit:
                    del self._held[key]
            self._changed.notify_all()
