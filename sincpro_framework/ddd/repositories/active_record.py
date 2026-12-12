"""Optional model methods backed by the common repository of the current operation."""

from collections.abc import Mapping, Sequence
from typing import Any, Self

from sincpro_framework.common.units import current_units_of_work
from sincpro_framework.common.units.unit_of_work import execution_owner
from sincpro_framework.context import context_executions
from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.criteria import Bucket, Criteria
from sincpro_framework.ddd.entity.entity_collection import Count, EntityCollection
from sincpro_framework.ddd.repositories.capabilities import Analyzes
from sincpro_framework.ddd.repositories.repository import IRepository


def _repository_for_model(model: type) -> "IRepository | None":
    execution = context_executions.current_node()
    if execution is None:
        unit_of_work = next(current_units_of_work(), None)
        return unit_of_work.repository if unit_of_work is not None else None

    repository = execution.repository
    model_base = execution.active_record_model
    if not isinstance(repository, IRepository) or model_base is None:
        return None
    if not issubclass(model, model_base):
        return None
    if execution.repository_owner != execution_owner():
        return None

    for unit_of_work in current_units_of_work():
        if unit_of_work.repository._guard is repository:
            return unit_of_work.repository
    return repository


class _RepositoryDescriptor:
    def __get__(self, instance: object, owner: type) -> "IRepository":
        repository = _repository_for_model(owner)
        if repository is None:
            raise exceptions.ProgrammingError(
                f"{owner.__name__}.repository needs an active repository context "
                "that provisions this model"
            )
        repository._validate_unit_of_work()
        return repository


class ActiveRecordMixin:
    """Read and write through the repository configured for the current execution."""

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
