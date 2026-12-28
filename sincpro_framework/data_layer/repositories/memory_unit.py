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

- **Everything or nothing.** Each record is copied the first time the block is handed it or writes
  it; a block that raises puts every one back, and what it added is gone. A record of the caller's —
  new, or a copy — is left as it was given: a version raised, a moment stamped, an event recorded
  are those of a write that never was.
- **What is written is what was saved.** A record changed in the block but never saved is put back
  when the block ends, as the engine leaves it unwritten.
- **A row claimed is held.** `for_update` takes the record until the block ends — another block,
  on another thread, waits; `skip_locked` passes over it; `nowait` refuses at once (`TimedOut`).
- **Nesting joins.** A `context()` inside another is the same unit.
- **What another wrote stands.** A record the block only read, and another block wrote since —
  saved, replaced or deleted —, is left as that block wrote it.

What it does not promise is isolation: one block sees what another wrote before it commits — the
store is one dict. A test of a race claims its rows, as production does. Nor does a refused write
end the block: on a database it undoes the unit whole, and what may be refused goes in a
`savepoint()`, which this store does not have.
"""

import threading
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from sincpro_framework.data_layer import exceptions
from sincpro_framework.ddd.entity.entity import RECORDED
from sincpro_framework.ddd.entity.entity_collection import identity_of
from sincpro_framework.sincpro_logger import logger

WAIT_FOR_A_ROW = 30.0
"""Seconds a claim waits for another block's row before it gives up — a test that hangs on a
lock nobody releases fails instead."""

type Key = tuple[type, Any]


class HeldRecord(NamedTuple):
    """A record as the store held it before the block: the object, and a copy of what it was."""

    record: Any
    copy: Any


class GivenRecords:
    """The records of the caller's a write receives — new, or copies of what the store holds —, as
    they were given."""

    def __init__(self) -> None:
        self._given: dict[int, tuple[Any, dict[str, Any]]] = {}

    def remember(self, record: Any) -> None:
        """`record` as it is now, the first time it is given — with what it had recorded, a list
        a save adds to."""
        if id(record) in self._given or not hasattr(record, "__dict__"):
            return
        values = dict(record.__dict__)
        if RECORDED in values:
            values[RECORDED] = list(values[RECORDED])
        self._given[id(record)] = (record, values)

    def give_back(self) -> None:
        """Each one as it was given."""
        for record, values in self._given.values():
            record.__dict__.clear()
            record.__dict__.update(values)


@dataclass
class MemoryUnit:
    """One block of `context()`: the records as they were before it, the ones it saved, the rows it
    holds and what waits for its end."""

    thread: int = field(default_factory=threading.get_ident)
    """The thread that opened the block — the only one that joins it."""
    ended: bool = False
    """Whether the block ended — a copy of the context may still carry it."""
    before: dict[Key, HeldRecord | None] = field(default_factory=dict)
    """What the store held under each key the block reached — `None` where it held nothing."""
    given: GivenRecords = field(default_factory=GivenRecords)
    """The records of the caller's the block wrote."""
    last_write: dict[Key, int] = field(default_factory=dict)
    """The sequence number of each record's last write when the block first reached it."""
    own_write: dict[Key, int] = field(default_factory=dict)
    """The sequence number of the last write this block made on each record it wrote."""
    saved: set[Key] = field(default_factory=set)
    claimed: set[Key] = field(default_factory=set)
    waited: int = 0
    """How many rows it waited for another block to let go of: what it read before may have changed
    since."""
    after_commit: list[Callable[[], Any]] = field(default_factory=list)
    references: list[Any] = field(default_factory=list)
    """What its writes pointed at, taken under the filters of each write — judged when it
    commits, as a deferred foreign key is."""
    after_rollback: list[Callable[[], Any]] = field(default_factory=list)

    def remember(self, key: Key, held: Any, last_write: int) -> None:
        """`held` as it is now, and the sequence number of its last write, the first time the
        block reaches it — the number read before `held`, so a write in between shows."""
        if key not in self.before:
            self.before[key] = None if held is None else HeldRecord(held, deepcopy(held))
            self.last_write[key] = last_write

    def moved_on(self, key: Key, last_write: Mapping[Key, int]) -> bool:
        """Whether another block — on another thread, in a transaction of its own — wrote the
        record since this one last wrote it, or first reached it when it only read it: saved,
        replaced or deleted it. What that block committed stands, however this one ends."""
        known = self.own_write.get(key, self.last_write.get(key, 0))
        return last_write.get(key, 0) != known


def restored(stored: dict[type, dict[Any, Any]], key: Key, before: HeldRecord | None) -> None:
    """What the store held under `key`, as it was: the same object with the values it had, so
    whoever holds it sees them too; one the block added is gone.

        F-1 held with total 500; the block set total = 900 on it, or saved a copy over it
        restored(stored, (Invoice, "F-1"), before)   ->  None; the object held then, its total 500
        restored(stored, (Invoice, "F-9"), None)     ->  None; F-9, added by the block, gone

    An object with no attributes to put back — a class with slots — gives its place to its copy.
    """
    kind, identity = key
    held = stored.setdefault(kind, {})
    if before is None:
        held.pop(identity, None)
        return
    if not hasattr(before.record, "__dict__"):
        held[identity] = before.copy
        return
    before.record.__dict__.clear()
    before.record.__dict__.update(before.copy.__dict__)
    held[identity] = before.record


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
            unit.waited += waited > 0
            return True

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
