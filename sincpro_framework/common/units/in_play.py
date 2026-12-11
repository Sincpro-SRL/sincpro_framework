"""Which units of work are in play, whatever store opened them: a `ContextVar` each store's
`context()` adds its unit to for the block, and `in_a_unit_of_work()` that asks it.

Context: a unit belongs to the thread that opened it and ends with its block. A thread handed a
copy of the context (`ContextExecutor`, `ContextThread`, `in_context`) is outside it, and so is a
task that runs after the block ended — the same two rules every store follows to join a unit.
"""

import threading
from contextvars import ContextVar
from typing import Protocol


class UnitInPlay(Protocol):
    """What a store's unit of work says of itself: the thread that opened it and whether its
    block ended."""

    thread: int
    ended: bool


units_in_play: ContextVar[tuple[UnitInPlay, ...]] = ContextVar(
    "sincpro_units_in_play", default=()
)
"""Every store's units of work in play in this context, the innermost last."""


def in_a_unit_of_work() -> bool:
    """Whether this thread runs inside a unit of work of any store whose block has not ended.

    in_a_unit_of_work()                                   ->  False
    with repository.context(): in_a_unit_of_work()        ->  True
    """
    thread = threading.get_ident()
    return any(unit.thread == thread and not unit.ended for unit in units_in_play.get())
