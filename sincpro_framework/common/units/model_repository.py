"""The repository bound by a bus or store for the current execution."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from sincpro_framework.common.units.in_play import ExecutionOwner, execution_owner

if TYPE_CHECKING:
    from sincpro_framework.ddd.repositories.repository import IRepository


@dataclass
class _Scope:
    repository: "IRepository | None"
    unit: bool
    owner: ExecutionOwner = field(default_factory=execution_owner)


_active: ContextVar[_Scope | None] = ContextVar("sincpro_model_repository", default=None)


@contextmanager
def model_repository_scope(
    repository: "IRepository | None", *, unit: bool = False
) -> Iterator[None]:
    """Bind a bus's common repository or an explicitly opened unit of work."""
    active = _active.get()
    if (
        not unit
        and repository is not None
        and active is not None
        and active.repository is not None
        and active.unit
        and active.owner == execution_owner()
        and (active.repository is repository or active.repository._guard is repository)
    ):
        # A nested handler of this store must keep the already authorized unit.
        yield
        return
    scope = _Scope(repository, unit)
    token = _active.set(scope)
    try:
        yield
    finally:
        scope.repository = None  # A copy of the context can still hold the scope.
        _active.reset(token)


def active_model_repository() -> "IRepository | None":
    scope = _active.get()
    if scope is not None and scope.owner == execution_owner():
        return scope.repository
    return None
