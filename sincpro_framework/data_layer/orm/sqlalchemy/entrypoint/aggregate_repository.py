"""`DatabaseAggregateRepository[T]`: the baseline view of one aggregate, and every
capability the database repository has, with the aggregate already given.

    class Invoices(DatabaseAggregateRepository[Invoice]):
        def overdue(self, today: date) -> EntityCollection[Invoice]:
            return self.search(Criteria(selection=Condition(field="due", operator="<", value=today)))

        def unpaid_by_customer(self) -> list[dict[str, Any]]:
            return self.group_by(["customer_id"], Criteria(selection=…))

        def aged(self, today: date) -> EntityCollection[Invoice]:
            asked = Criteria(order=Sort.parse("due"))
            statement = self.statement(asked).where(InvoiceRow.due < today - timedelta(days=90))
            return self.run(statement, asked)            the door underneath, same envelope

    invoices = Invoices(self.repository)
    with invoices.context(isolation=Isolation.SERIALIZABLE) as unit:
        invoice = unit.get(invoice_id, for_update=True)  the same class, bound to one transaction
        invoice.pay()
        unit.save(invoice)

**Bound to the repository, never beside it.** Every call goes through `self.repository` — the
database repository a bounded context already injects — so hooks, scope, version checks and
named errors are the ones every other Feature gets. `context()` and `narrowed()` hand back this
same class over the bound repository, so a named question asked inside a transaction runs in it.
"""

from collections.abc import Callable, Generator, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any, Self

from sqlalchemy import Select
from sqlalchemy.orm import Session
from sqlalchemy.sql.expression import TextualSelect

from sincpro_framework.data_layer import exceptions
from sincpro_framework.data_layer.orm.sqlalchemy.domain.transaction import Isolation, Writes
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.repository import Repository
from sincpro_framework.data_layer.orm.sqlalchemy.services.workflows.reading import Explained
from sincpro_framework.ddd.criteria import (
    Bucket,
    Criteria,
    GroupingLevel,
    Pivot,
    Specification,
)
from sincpro_framework.ddd.entity.entity_collection import EntityCollection
from sincpro_framework.ddd.repositories.aggregate_repository import AggregateRepository
from sincpro_framework.ddd.repositories.capabilities import Upserted


class DatabaseAggregateRepository[T](AggregateRepository[T]):
    """One aggregate, read and written through the database repository with everything it
    answers: analysis, bulk writes, the unit of work, and SQLAlchemy underneath."""

    repository: Repository

    def __init__(self, repository: Repository, aggregate: type[T] | None = None) -> None:
        """Bound to the context's database repository; `aggregate` is read from the class
        parameter (`DatabaseAggregateRepository[Invoice]`) when not given."""
        super().__init__(repository, aggregate)

    # --- the unit of work -------------------------------------------------------------------
    @contextmanager
    def context(
        self,
        isolation: Isolation | None = None,
        read_only: bool = False,
        timeout: float | None = None,
        engine: Mapping[str, Any] | None = None,
        writes: Writes | None = None,
        separate: bool = False,
    ) -> Generator[Self]:
        """This view over one transaction — `Repository.context`, with the same options."""
        with self.repository.context(
            isolation, read_only, timeout, engine, writes, separate
        ) as unit:
            yield self.bound_to(unit)

    def narrowed(self, scope: Criteria) -> Self:
        """This view through a filter nothing can widen — `Repository.narrowed`."""
        return self.bound_to(self.repository.narrowed(scope))

    @contextmanager
    def savepoint(self) -> Generator[None]:
        """A part of the unit of work that can fail on its own — `Repository.savepoint`."""
        with self.repository.savepoint():
            yield

    def commit(self) -> None:
        """Ends the current transaction and starts the next, in the same unit of work —
        `Repository.commit`, for a long process that must be durable batch by batch."""
        self.repository.commit()

    def flush(self) -> None:
        """Writes what is pending without committing — `Repository.flush`."""
        self.repository.flush()

    def after_commit(self, callback: Callable[[], Any]) -> None:
        """Runs `callback` once the unit of work committed, never if it is undone —
        `Repository.after_commit`."""
        self.repository.after_commit(callback)

    def after_rollback(self, callback: Callable[[], Any]) -> None:
        """Runs `callback` once the unit of work, or its savepoint, was undone —
        `Repository.after_rollback`."""
        self.repository.after_rollback(callback)

    def retrying[R](
        self,
        work: Callable[[], R],
        attempts: int = 3,
        on: type[Exception] | tuple[type[Exception], ...] = (
            exceptions.StaleAggregate,
            exceptions.TransactionConflict,
        ),
        wait: float = 0.05,
    ) -> R:
        """Runs `work` again when it lost a race (a stale version, a conflicting transaction)
        and gives up saying so — `Repository.retrying`."""
        return self.repository.retrying(work, attempts, on, wait)

    @property
    def session(self) -> Session:
        """The session of the unit of work in play — SQLAlchemy whole, inside the same
        transaction."""
        return self.repository.session

    # --- analysis ---------------------------------------------------------------------------
    def distinct(self, field: str, criteria: Criteria | None = None) -> list[Any]:
        """The values one column of this aggregate holds, each once — `Repository.distinct`.

        invoices.distinct("state")   ->  ['draft', 'posted']
        """
        return self.repository.distinct(self.aggregate, field, criteria)

    def measures(self, criteria: Criteria | None = None, **measures: Any) -> dict[str, Any]:
        """Folds over the whole result set, each named by the caller — `Repository.measures`.

        invoices.measures(total=("sum", "amount"))   ->  {'total': Decimal('1830.50')}
        """
        return self.repository.measures(self.aggregate, criteria, **measures)

    def group_by(
        self, by: Sequence[str], criteria: Criteria | None = None
    ) -> list[dict[str, Any]]:
        """Counts per bucket over the whole result set — `Repository.group_by`.

        invoices.group_by(["state"])   ->  [{'state': 'draft', 'count': 3}, …]
        """
        return self.repository.group_by(self.aggregate, by, criteria)

    def group_by_levels(self, criteria: Criteria | None = None) -> list[Bucket]:
        """The result set split by the criteria's `grouping`, each bucket with the criteria
        that opens it — `Repository.group_by_levels`."""
        return self.repository.group_by_levels(self.aggregate, criteria)

    def count_groups(self, criteria: Criteria) -> int:
        """How many groups the first level of the criteria's grouping makes, whatever page of
        them was asked — `Repository.count_groups`.

        members.count_groups(by_surname)   ->  812
        """
        return self.repository.count_groups(self.aggregate, criteria)

    def pivot(
        self,
        rows: Sequence[str | GroupingLevel],
        columns: Sequence[str | GroupingLevel],
        criteria: Criteria | None = None,
        **measures: Any,
    ) -> Pivot:
        """Groups crossed by groups, with folded cells and margins — `Repository.pivot`."""
        return self.repository.pivot(self.aggregate, rows, columns, criteria, **measures)

    def export(
        self, criteria: Criteria | None = None, specification: Specification | None = None
    ) -> Iterator[dict[str, Any]]:
        """Every matching record as a dictionary, walked a page at a time so a large report
        is never held in memory — `Repository.export`."""
        return self.repository.export(self.aggregate, criteria, specification)

    # --- writing past the aggregate ---------------------------------------------------------
    def upsert(
        self,
        record: T | Sequence[T],
        on: Sequence[str],
        update: Sequence[str] | None = None,
    ) -> Upserted:
        """Inserts each record or overwrites the stored one with the same `on` — no version
        check, by definition — `Repository.upsert`."""
        return self.repository.upsert(record, on, update)

    def update_all(self, criteria: Criteria, values: Mapping[str, Any]) -> int:
        """Sets `values` on every matching row in one statement, past the aggregate's hooks
        and cascade; answers how many rows — `Repository.update_all`."""
        return self.repository.update_all(self.aggregate, criteria, values)

    def remove_all(self, criteria: Criteria) -> int:
        """Deletes every matching row in one statement, no hook and no cascade; answers how
        many rows — `Repository.remove_all`."""
        return self.repository.remove_all(self.aggregate, criteria)

    # --- the door underneath ----------------------------------------------------------------
    def statement(self, criteria: Criteria | None = None) -> Select[Any]:
        """This criteria as an ordinary `Select` over the aggregate's table, to take further."""
        return self.repository.statement(self.aggregate, criteria or Criteria())

    def search_sql(
        self, statement: TextualSelect, criteria: Criteria | None = None
    ) -> EntityCollection[T]:
        """A page of this aggregate read from a statement the caller wrote — a join or a
        subquery — with the criteria applied over it. `Repository.search_sql`."""
        return self.repository.search_sql(self.aggregate, statement, criteria)

    def run(
        self, statement: Select[Any], criteria: Criteria | None = None
    ) -> EntityCollection[T]:
        """A statement built from `statement()`, executed and wrapped in the usual envelope."""
        return self.repository.run(self.aggregate, statement, criteria or Criteria())

    def explain(self, criteria: Criteria | None = None) -> Explained:
        """What this criteria becomes — SQL, dropped parts, relations, statement count —
        without running it — `Repository.explain`."""
        return self.repository.explain(self.aggregate, criteria)
