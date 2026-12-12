"""Opt-in class and instance access to the repository composed for an operation."""

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Generic, Protocol, Self, cast

from typing_extensions import TypeVar

from sincpro_framework.common.units.in_play import ExecutionOwner, execution_owner
from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.criteria import Criteria
from sincpro_framework.ddd.entity.entity_collection import EntityCollection
from sincpro_framework.ddd.repositories.aggregate_repository import AggregateRepository
from sincpro_framework.ddd.repositories.repository import IRepository


class ModelReader[T](Protocol):
    """The typed read surface a model can use, including through a remote adapter."""

    def get(
        self,
        identity: Any,
        for_update: bool = False,
        skip_locked: bool = False,
        nowait: bool = False,
        detail: Criteria | None = None,
    ) -> T | None: ...

    def search(
        self,
        criteria: Criteria | None = None,
        for_update: bool = False,
        skip_locked: bool = False,
        nowait: bool = False,
    ) -> EntityCollection[T]: ...

    def browse(self, ids: Sequence[Any]) -> EntityCollection[T]: ...


@dataclass
class _Scope:
    providers: dict[type, Callable[[], ModelReader[Any]] | None]
    unit: IRepository | None
    owner: ExecutionOwner = field(default_factory=execution_owner)
    ended: bool = False
    resolved: dict[type, ModelReader[Any]] = field(default_factory=dict)

    def repository_for(self, model: type) -> ModelReader[Any]:
        if self.unit is not None:
            self.unit._check_model_scope()
        if model in self.resolved:
            return self.resolved[model]
        if model not in self.providers:
            raise exceptions.ProgrammingError(
                f"{model.__name__} has no provider in the active model repository scope"
            )
        provider = self.providers[model]
        repository = provider() if provider is not None else None
        if provider is None or isinstance(repository, AggregateRepository):
            if self.unit is None:
                raise exceptions.ProgrammingError(
                    f"{model.__name__} requires a repository bound to the operation"
                )
            if isinstance(repository, AggregateRepository):
                if not issubclass(repository.aggregate, model):
                    raise exceptions.ProgrammingError(
                        f"{model.__name__} is bound to a repository for "
                        f"{repository.aggregate.__name__}"
                    )
                repository = repository.bound_to(self.unit)
            else:
                repository = AggregateRepository(self.unit, model)
        if repository is None:
            raise exceptions.ProgrammingError(
                f"{model.__name__}'s provider returned no repository"
            )
        self.resolved[model] = repository
        return repository


_active: ContextVar[_Scope | None] = ContextVar("sincpro_model_repositories", default=None)


class ModelRepositories:
    """The bindings a bounded context installs at composition time.

    Register a model alone for the existing aggregate repository view, or supply a zero-argument
    provider such as a Dependency Injector Factory. An AggregateRepository supplied by a
    provider is rebound to the exact unit given to activate(), preserving its named queries.
    A standalone reader such as an API adapter supplies its own authorized access.
    """

    def __init__(self) -> None:
        self._providers: dict[type, Callable[[], ModelReader[Any]] | None] = {}

    def register[M](
        self, model: type[M], provider: Callable[[], ModelReader[M]] | None = None
    ) -> Self:
        if model in self._providers:
            raise exceptions.ProgrammingError(
                f"{model.__name__} already has a model repository binding"
            )
        self._providers[model] = provider
        return self

    @contextmanager
    def activate(self, unit: IRepository | None = None) -> Iterator[None]:
        """Resolve models against this operation's repository until the block exits.

        For a transactional store, pass the unit returned by its context manager. Nested
        activation replaces the bindings for the duration of its block. A different thread
        or asyncio task needs its own activation, even if it inherits the ContextVar.
        """
        scope = _Scope(self._providers.copy(), unit)
        token = _active.set(scope)
        try:
            yield
        finally:
            scope.ended = True
            scope.resolved.clear()
            scope.unit = None
            _active.reset(token)


class _RepositoryDescriptor[R]:
    def __get__(self, instance: object, owner: type) -> R:
        scope = _active.get()
        if scope is None or scope.ended or scope.owner != execution_owner():
            raise exceptions.ProgrammingError(
                f"{owner.__name__}.repository needs an active model repository scope"
            )
        return cast(R, scope.repository_for(owner))


_Reader = TypeVar("_Reader", default=ModelReader[Any])
_Writable = TypeVar("_Writable", default=AggregateRepository[Any])


class RepositoryReadable(Generic[_Reader]):
    """Enables class reads. Specialize with a concrete repository for its named methods."""

    repository = _RepositoryDescriptor[_Reader]()

    @classmethod
    def get(
        cls,
        identity: Any,
        for_update: bool = False,
        skip_locked: bool = False,
        nowait: bool = False,
        detail: Criteria | None = None,
    ) -> Self | None:
        reader = cast(ModelReader[Self], cls.repository)
        return reader.get(identity, for_update, skip_locked, nowait, detail)

    @classmethod
    def search(
        cls,
        criteria: Criteria | None = None,
        for_update: bool = False,
        skip_locked: bool = False,
        nowait: bool = False,
    ) -> EntityCollection[Self]:
        reader = cast(ModelReader[Self], cls.repository)
        return reader.search(criteria, for_update, skip_locked, nowait)

    @classmethod
    def browse(cls, ids: Sequence[Any]) -> EntityCollection[Self]:
        reader = cast(ModelReader[Self], cls.repository)
        return reader.browse(ids)


class RepositoryWritable(RepositoryReadable[_Writable]):
    """Adds explicit persistence for a root through the same repository as its reads."""

    def save(self) -> None:
        save = getattr(type(self).repository, "save", None)
        if not callable(save):
            raise exceptions.ProgrammingError(
                f"{type(self).__name__}'s repository does not support save()"
            )
        save(self)
