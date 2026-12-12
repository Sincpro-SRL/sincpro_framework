"""Track the active units of work across repository implementations."""

from asyncio import Task, current_task
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Thread, current_thread
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from sincpro_framework.ddd.repositories.repository import IRepository

type ExecutionOwner = tuple[Thread, Task[Any] | None]


def execution_owner() -> ExecutionOwner:
    try:
        task = current_task()
    except RuntimeError:
        task = None
    return current_thread(), task


class ActiveUnitOfWork(Protocol):
    repository: "IRepository"
    owner: ExecutionOwner
    ended: bool


_active_units: ContextVar[tuple[ActiveUnitOfWork, ...]] = ContextVar(
    "sincpro_active_units_of_work", default=()
)


def current_units_of_work() -> Iterator[ActiveUnitOfWork]:
    """Yield this execution's active units of work from the innermost out."""
    units = _active_units.get()
    if units:
        owner = execution_owner()
        yield from (
            unit for unit in reversed(units) if unit.owner == owner and not unit.ended
        )


def in_a_unit_of_work() -> bool:
    """Whether this execution is inside an active unit of work."""
    return next(current_units_of_work(), None) is not None


@contextmanager
def track_unit_of_work(unit_of_work: ActiveUnitOfWork) -> Iterator[None]:
    token = _active_units.set((*_active_units.get(), unit_of_work))
    try:
        yield
    finally:
        unit_of_work.ended = True
        _active_units.reset(token)
