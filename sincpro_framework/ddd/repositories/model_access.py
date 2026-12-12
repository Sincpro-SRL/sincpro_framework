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
from sincpro_framework.ddd.repositories.aggregate_repository import AggregateRepository

if TYPE_CHECKING:
    from sincpro_framework.ddd.repositories.repository import IRepository


@dataclass
class _Scope:
    repository: "IRepository | None"
    owner: ExecutionOwner = field(default_factory=execution_owner)


_active: ContextVar[_Scope | None] = ContextVar("sincpro_model_repository", default=None)


@contextmanager
def model_repository_scope(repository: "IRepository") -> Iterator[None]:
    """Bind the existing repository for the duration of an operation."""
    scope = _Scope(repository)
    token = _active.set(scope)
    try:
        yield
    finally:
        scope.repository = None  # A copy of the context can still hold the scope.
        _active.reset(token)


class _RepositoryDescriptor:
    def __get__[T](self, instance: object, owner: type[T]) -> AggregateRepository[T]:
        scope = _active.get()
        if scope is None or scope.repository is None or scope.owner != execution_owner():
            raise exceptions.ProgrammingError(
                f"{owner.__name__}.repository needs an active repository context"
            )
        scope.repository._check_model_scope()
        return AggregateRepository(scope.repository, owner)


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
        return cls.repository.get(identity, for_update, skip_locked, nowait, detail)

    @classmethod
    def search(
        cls,
        criteria: Criteria | None = None,
        for_update: bool = False,
        skip_locked: bool = False,
        nowait: bool = False,
    ) -> EntityCollection[Self]:
        return cls.repository.search(criteria, for_update, skip_locked, nowait)

    @classmethod
    def browse(cls, ids: Sequence[Any]) -> EntityCollection[Self]:
        return cls.repository.browse(ids)


class RepositoryWritable(RepositoryReadable):
    """Persist a root through the same repository used for its reads."""

    def save(self) -> None:
        self.repository.save(self)
