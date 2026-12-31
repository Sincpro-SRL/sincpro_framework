"""An aggregate that finds its own records through its bounded context's repository — opt-in,
over the same Data Mapper and Unit of Work (docs/core/persistence/active-record.md)."""

from collections.abc import Sequence
from contextlib import AbstractContextManager, nullcontext
from typing import Any, ClassVar, Self

from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.criteria import Bucket, Criteria
from sincpro_framework.ddd.entity.entity_collection import Count, EntityCollection
from sincpro_framework.ddd.repositories.capabilities import Analyzes, Transacts
from sincpro_framework.ddd.repositories.repository import IRepository


class _BoundRepository:
    """`Model.repository`: the repository the model's mixin was bound to, or a refusal that says
    how to bind it — never an `AttributeError` far from the cause."""

    def __get__(self, instance: object, owner: type) -> IRepository:
        bound: IRepository | None = getattr(owner, "_bound_repository", None)
        if bound is None:
            raise exceptions.ProgrammingError(
                f"{owner.__name__} has no repository: its bounded context binds its mixin with "
                "bounded_context.configure_active_record_model(Mixin, repository) where it registers its "
                "dependencies"
            )
        return bound


class ActiveRecordMixin:
    """The models of one bounded context, finding and saving their records through the repository
    its Features use. A context subclasses it once and binds it
    (`billing.configure_active_record_model`); its models inherit that subclass.

        Due.pending_of(member)   ->  Due.fetch_all(...)  ->  repository.fetch_all(Due, ...)

    Context: a selection that is part of an aggregate's language was written again in every
    Feature that needed it, and the aggregate thinned out. Calling the context's own repository
    keeps mapping, sessions, hooks and the call's access rules where they are.
    """

    repository: ClassVar[_BoundRepository] = _BoundRepository()
    _bound_repository: ClassVar[IRepository | None] = None

    @classmethod
    def _bind_repository(cls, repository: IRepository) -> None:
        """Binds this mixin, and every model that inherits it, to `repository` — once: another
        repository for the same mixin is refused, because a model reads one context's records.
        """
        if not isinstance(repository, IRepository):
            raise exceptions.ProgrammingError(
                f"{cls.__name__} requires a repository that implements IRepository"
            )
        bound = vars(cls).get("_bound_repository")
        if bound is not None and bound is not repository:
            raise exceptions.ProgrammingError(
                f"{cls.__name__} already has a repository; use a mixin per bounded context"
            )
        cls._bound_repository = repository

    @classmethod
    def repository_session(cls) -> AbstractContextManager[IRepository]:
        """The repository's unit of work, for a model method that groups its own writes; it
        joins the one in play.

            with Due.repository_session():
                ...                     several saves: all or none

        Context: a model call opens and closes its own session, so reading one needs nothing
        around it; composing several operations is the application's
        (`self.repository.context()` in a Feature). Named for what it opens — a session of the
        repository — where `context` said nothing.
        """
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
        """The record with this identity, or `None` — locked for the unit of work with
        `for_update`, with the relations `detail` asks for."""
        return cls.repository.get(cls, identity, for_update, skip_locked, nowait, detail)

    @classmethod
    def search(
        cls,
        criteria: Criteria | None = None,
        for_update: bool = False,
        skip_locked: bool = False,
        nowait: bool = False,
    ) -> EntityCollection[Self]:
        """One page of the records a criteria selects, its total and its next page beside them."""
        return cls.repository.search(cls, criteria, for_update, skip_locked, nowait)

    @classmethod
    def browse(cls, ids: Sequence[Any]) -> EntityCollection[Self]:
        """The records with these identities, in that order; one that is not stored is left out."""
        return cls.repository.browse(cls, ids)

    @classmethod
    def fetch_all(cls, criteria: Criteria | None = None) -> EntityCollection[Self]:
        """Read the complete result when it is known to be small."""
        return cls.repository.fetch_all(cls, criteria)

    @classmethod
    def count(cls, criteria: Criteria | None = None) -> Count:
        """How many records a criteria selects."""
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
    def measures(cls, criteria: Criteria | None = None, **measures: Any) -> dict[str, Any]:
        """Folds over every match, each named by the caller — as the repository's `measures`.

        Payment.measures(under_review, total=("sum", "amount"))   ->  {'total': Decimal(...)}
        """
        return cls._analytics().measures(cls, criteria, **measures)

    @classmethod
    def group_by(
        cls, by: Sequence[str], criteria: Criteria | None = None
    ) -> list[dict[str, Any]]:
        """A row per distinct combination of the fields `by`, with how many records it holds."""
        return cls._analytics().group_by(cls, by, criteria)

    @classmethod
    def group_by_levels(cls, criteria: Criteria | None = None) -> list[Bucket]:
        """The groups the criteria's `grouping` asks for, level inside level."""
        return cls._analytics().group_by_levels(cls, criteria)

    @classmethod
    def count_groups(cls, criteria: Criteria) -> int:
        """How many groups its first level has, whatever the page of them asked."""
        return cls._analytics().count_groups(cls, criteria)

    @classmethod
    def distinct(cls, field: str, criteria: Criteria | None = None) -> list[Any]:
        """Each value `field` holds among the records selected, once and in order."""
        return cls._analytics().distinct(cls, field, criteria)

    def save(self) -> None:
        """Saved through the repository its mixin was bound to."""
        self.repository.save(self)
