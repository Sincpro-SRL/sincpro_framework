"""Which units of work are in play, whatever store opened them: a `ContextVar` each store's
`context()` adds its unit to for the block, and `in_a_unit_of_work()` that asks it.

A unit belongs to the thread and asyncio task that opened it, and ends with its block.
A copy of the context can carry the unit without giving its new execution ownership.
"""

from asyncio import Task, current_task
from contextvars import ContextVar
from threading import Thread, current_thread
from typing import Any, Protocol

type ExecutionOwner = tuple[Thread, Task[Any] | None]


def execution_owner() -> ExecutionOwner:
    try:
        task = current_task()
    except RuntimeError:  # synchronous execution with no running event loop
        task = None
    return current_thread(), task


class UnitInPlay(Protocol):
    """What a store's unit of work says of itself: the execution that opened it and whether its
    block ended."""

    owner: ExecutionOwner
    ended: bool


units_in_play: ContextVar[tuple[UnitInPlay, ...]] = ContextVar(
    "sincpro_units_in_play", default=()
)
"""Every store's units of work in play in this context, the innermost last."""


def in_a_unit_of_work() -> bool:
    """Whether this execution runs inside a unit of work whose block has not ended.

    in_a_unit_of_work()                                   ->  False
    with repository.context(): in_a_unit_of_work()        ->  True
    """
    units = units_in_play.get()
    if not units:
        return False
    owner = execution_owner()
    return any(unit.owner == owner and not unit.ended for unit in units)
