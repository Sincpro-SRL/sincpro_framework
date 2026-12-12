"""The unit of work in play, per database, on this thread or task — what a repository that was
not handed one joins.

    with self.repository.context():                    opened here, explicitly
        self.feature_bus(CommandPostInvoices(…))       its Feature's self.repository joins it
        self.feature_bus(CommandReconcile(…))          …and so does this one
    →  one commit for both, or one rollback

**Opened explicitly, joined implicitly — and only on the same `Database`.** A unit of work is
always opened by a `context()` somebody wrote; what is implicit is only that a call made inside
it, on the same database, runs in it rather than committing on its own. That is the propagation
Spring calls `REQUIRED` and .NET's `TransactionScope` gives by default. A repository on another
`Database` never joins: two engines share no transaction, and pretending they did is the
two-phase commit this framework does not offer — that is the outbox's and the saga's job.

A `ContextVar` holds the units, each owned by the thread and task that opened it. Work handed
a copy of the context joins only while it runs in the owning execution and the unit is open.
"""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from sincpro_framework.common.units import units_in_play
from sincpro_framework.common.units.in_play import ExecutionOwner, execution_owner
from sincpro_framework.data_layer.orm.sqlalchemy.domain.transaction import Transaction


@dataclass
class InPlay:
    """A unit of work being run: its session, and what its transaction was opened with."""

    session: Session
    transaction: Transaction
    owner: ExecutionOwner = field(default_factory=execution_owner)
    ended: bool = False
    """Whether its block ended — a copy of the context may still carry it."""


_in_play: ContextVar[tuple[tuple[object, InPlay], ...]] = ContextVar(
    "sincpro_unit_of_work_in_play", default=()
)
"""Per database, by identity: a `Database` is one engine and one pool, and only the same one
can share a transaction."""


def in_play(database: object) -> InPlay | None:
    """The unit of work this execution opened on this database and that has not ended, or
    `None`."""
    units = _in_play.get()
    if not units:
        return None
    owner = execution_owner()
    for one, unit in reversed(units):
        if one is database and unit.owner == owner and not unit.ended:
            return unit
    return None


@contextmanager
def playing(database: object, session: Session, transaction: Transaction) -> Generator[None]:
    """Makes this unit of work the one in play on `database` for the block. Ends before the
    commit, so what runs after it — `after_commit` — writes through a unit of work of its own.
    Also in play for any store (`units_in_play`): what leaves the process asks it.
    """
    unit = InPlay(session, transaction)
    token = _in_play.set((*_in_play.get(), (database, unit)))
    in_any_store = units_in_play.set((*units_in_play.get(), unit))
    try:
        yield
    finally:
        unit.ended = True
        units_in_play.reset(in_any_store)
        _in_play.reset(token)
