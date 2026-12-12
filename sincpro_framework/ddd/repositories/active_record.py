"""Optional model methods backed by the bounded context’s repository."""

from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from typing import Any, ClassVar, Self

from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.criteria import Bucket, Criteria
from sincpro_framework.ddd.entity.entity_collection import Count, EntityCollection
from sincpro_framework.ddd.repositories.capabilities import Analyzes, Transacts
from sincpro_framework.ddd.repositories.repository import IRepository


class ActiveRecordMixin:
    """Use the repository assigned to the bounded context's Active Record mixin."""

    repository: ClassVar[IRepository]

    @classmethod
    def _bind_repository(cls, repository: IRepository) -> None:
        if not isinstance(repository, IRepository):
            raise exceptions.ProgrammingError(
                f"{cls.__name__} requires a repository that implements IRepository"
            )
        configured = vars(cls).get("repository")
        if configured is not None and configured is not repository:
            raise exceptions.ProgrammingError(
                f"{cls.__name__} already has a repository; use a mixin per bounded context"
            )
        cls.repository = repository

    @classmethod
    def context(cls) -> AbstractContextManager[IRepository]:
        repository = cls.repository
        if isinstance(repository, Transacts):
            return repository.context()
        return nullcontext(repository)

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

    @classmethod
    def fetch_all(cls, criteria: Criteria | None = None) -> EntityCollection[Self]:
        """Read the complete result when it is known to be small."""
        return cls.repository.fetch_all(cls, criteria)

    @classmethod
    def count(cls, criteria: Criteria | None = None) -> Count:
        return cls.repository.count(cls, criteria)

    @classmethod
    def _analytics(cls) -> Analyzes:
        repository = cls.repository
        if not isinstance(repository, Analyzes):
            raise exceptions.ProgrammingError(
                f"{type(repository).__name__} does not support analytics for {cls.__name__}"
            )
        return repository

    @classmethod
    def measures(
        cls, measures: Mapping[str, Any], criteria: Criteria | None = None
    ) -> dict[str, Any]:
        return cls._analytics().measures(cls, criteria, **measures)

    @classmethod
    def group_by(
        cls, by: Sequence[str], criteria: Criteria | None = None
    ) -> list[dict[str, Any]]:
        return cls._analytics().group_by(cls, by, criteria)

    @classmethod
    def group_by_levels(cls, criteria: Criteria | None = None) -> list[Bucket]:
        return cls._analytics().group_by_levels(cls, criteria)

    @classmethod
    def count_groups(cls, criteria: Criteria) -> int:
        return cls._analytics().count_groups(cls, criteria)

    @classmethod
    def distinct(cls, field: str, criteria: Criteria | None = None) -> list[Any]:
        return cls._analytics().distinct(cls, field, criteria)

    def save(self) -> None:
        self.repository.save(self)
