"""Optional model methods backed by the common repository of the current operation."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Self

from sincpro_framework.common.units.in_play import ExecutionOwner, execution_owner
from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.criteria import Criteria
from sincpro_framework.ddd.entity.entity_collection import EntityCollection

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


class _RepositoryDescriptor:
    def __get__(self, instance: object, owner: type) -> "IRepository":
        scope = _active.get()
        if scope is None or scope.repository is None or scope.owner != execution_owner():
            raise exceptions.ProgrammingError(
                f"{owner.__name__}.repository needs an active repository context"
            )
        scope.repository._check_model_scope()
        return scope.repository


class RepositoryReadable:
    """Look up a model through the common repository of the active unit of work."""

    repository = _RepositoryDescriptor()

    @classmethod
    def get(
        cls,
        identity: Any,
        for_update: bool = False,
        skip_locked: bool = False,
        nowait: bool = False,
        detail: Criteria | None = None,
    ) -> Self | None:
        return cls.repository.get(cls, identity, for_update, skip_locked, nowait, detail)

    @classmethod
    def search(
        cls,
        criteria: Criteria | None = None,
        for_update: bool = False,
        skip_locked: bool = False,
        nowait: bool = False,
    ) -> EntityCollection[Self]:
        return cls.repository.search(cls, criteria, for_update, skip_locked, nowait)

    @classmethod
    def browse(cls, ids: Sequence[Any]) -> EntityCollection[Self]:
        return cls.repository.browse(cls, ids)


class RepositoryWritable(RepositoryReadable):
    """Persist a root through the same repository used for its reads."""

    def save(self) -> None:
        self.repository.save(self)
