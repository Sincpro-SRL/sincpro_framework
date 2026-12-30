"""What reading and writing share: one database, the session a call runs in, the scope it was
narrowed to and what its transaction was opened with."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import ColumnElement, and_
from sqlalchemy.orm import Session

from sincpro_framework.data_layer import exceptions
from sincpro_framework.data_layer.orm.sqlalchemy.domain.transaction import Transaction
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.database import (
    ENDED,
    Database,
)
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.unit_in_play import in_play
from sincpro_framework.data_layer.orm.sqlalchemy.services import (
    data_filtering,
    sql_translator,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.aggregation import (
    WITHOUT_PERCENTILES,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.event_mapping import is_mapped_event
from sincpro_framework.data_layer.orm.sqlalchemy.services.model_introspection import (
    ModelIntrospection,
)
from sincpro_framework.ddd.criteria import (
    Criteria,
    Expression,
    Node,
)
from sincpro_framework.ddd.entity.entity_meta import Meta
from sincpro_framework.ddd.entity.mixins.archivable import archived_mask
from sincpro_framework.ddd.events import DomainEvent
from sincpro_framework.ddd.repositories.capabilities import StoreCapabilities
from sincpro_framework.ddd.repositories.data_filters import holds_for
from sincpro_framework.ddd.repositories.hooks import Hooks
from sincpro_framework.ddd.repositories.publication import Publishes, PublishOnCommit
from sincpro_framework.ddd.repositories.repository import IRepository

WITHOUT_ROW_LOCKS = frozenset({"sqlite"})
"""The dialects that drop `FOR UPDATE`: SQLite locks the whole database on its first write, so
there is no row to hold — the second writer fails at its write instead."""

WITH_SKIP_LOCKED = frozenset({"postgresql", "mysql", "mariadb", "oracle"})
"""The dialects that render `SKIP LOCKED` and `NOWAIT`."""


class RepositoryState(IRepository):
    """One database seen through one session, one scope and one transaction — the state every
    reading and every write of the repository runs in."""

    def __init__(
        self,
        database: Database,
        hooks: Hooks | None = None,
        session: Session | None = None,
        scope: Criteria | None = None,
        guard: "IRepository | None" = None,
        transaction: Transaction | None = None,
        publish_on_commit: PublishOnCommit | Publishes | None = None,
    ) -> None:
        """`hooks` second, so a wiring reads as what it is — `Repository(database, billing_hooks)`.
        The rest are what a unit of work and a narrowing carry: its session, its scope, what
        the transaction was opened with, and the repository they are a view of.

            Repository(database, billing_hooks)
                ->  no session held (it joins a unit of work in play), no scope,
                    Transaction() — what the database does on its own
            Repository(database, session=session, scope=mine, transaction=asked)
                ->  the view `context()` hands its block, bound to that session

        `publish_on_commit` hands what a write recorded to a publisher once it committed — a
        unit of work and a narrowing publish as the repository they are a view of.

            Repository(database, billing_hooks, publish_on_commit=rabbit)

        Nothing is opened here: a repository holds a session only when it is handed one.
        """
        super().__init__(hooks, guard, publish_on_commit)
        self.database = database
        self._handed = session
        self._scope = scope
        self._opened_with = transaction or Transaction()

    def _keeps(self, kind: type) -> bool:
        """An event is held only when its class has an event table; every other kind is."""
        return not issubclass(kind, DomainEvent) or is_mapped_event(kind)

    @property
    def _held(self) -> Session | None:
        """The session `context()` handed this repository, for as long as its unit of work runs.
        Once it ended nobody commits that session, and a write in it would be lost without a
        word: the repository goes on as the one the unit came from.

            with repository.context() as unit: …
            unit.save(invoice)              ->  committed on its own, as `repository.save` does
            with unit.context() as another  ->  a unit of work of its own
        """
        if self._handed is None or ENDED in self._handed.info:
            return None
        return self._handed

    @property
    def _bound(self) -> Session | None:
        """The session this repository runs in: the one it was handed by `context()`, or the
        unit of work in play on its database — so a Feature called inside another one's
        `context()` writes in that transaction instead of committing on its own."""
        if self._held is not None:
            return self._held
        joined = in_play(self.database)
        return joined.session if joined is not None else None

    @property
    def _transaction(self) -> Transaction:
        """What the transaction it runs in was opened with — read-only, writes saved — the
        joined one's when it joined, and what the database does on its own outside of any."""
        if self._held is not None:
            return self._opened_with
        joined = in_play(self.database)
        return joined.transaction if joined is not None else Transaction()

    def _dialect(self) -> str:
        """The engine underneath, by name. Read for the one decision that depends on it:
        whether it can compute a percentile."""
        return self.database.engine.dialect.name

    @property
    def capabilities(self) -> StoreCapabilities:
        """Read off the engine underneath, because one class runs on several.

        Postgres    row locks · skip_locked · nowait · savepoints · percentiles
        SQLite      savepoints — no row locks, no percentiles
        """
        dialect = self._dialect()
        return StoreCapabilities(
            row_locks=dialect not in WITHOUT_ROW_LOCKS,
            skip_locked=dialect in WITH_SKIP_LOCKED,
            nowait=dialect in WITH_SKIP_LOCKED,
            savepoints=True,
            percentiles=dialect not in WITHOUT_PERCENTILES,
        )

    def _asked(self, model: type | None, meta: Meta, criteria: Criteria) -> Any:
        """The filter that actually runs: what the caller asked, and what the repository adds.
        `model` is `None` for the rows of a statement, which are no aggregate to archive.

        1. The scope, when this repository is narrowed, refused outright if this aggregate —
           or this statement — cannot answer it.
        2. Final: what the criteria asks of the archived records (`archived_mask`).
        """
        expression = criteria.expression
        if self._scope is not None:
            accepted, dropped = meta.accept(self._scope.expression)
            if dropped or accepted is None:
                raise exceptions.ProgrammingError(
                    f"{meta.aggregate} cannot answer the scope this repository was narrowed "
                    f"by ({', '.join(one.field for one in dropped) or 'nothing survived'}); "
                    "reading it wide is not an option"
                )
            expression = Node.combined(accepted, expression)
        return Node.combined(expression, archived_mask(model, criteria))

    def _readable(self, entity: type) -> ColumnElement[bool] | None:
        """What a statement that crosses to a class may look at, as a clause over its table: what
        the data filters of the database let the caller read of it, and the scope this repository
        was narrowed by where the class can answer it. `None` when it is every row."""
        limits = [data_filtering.read_clause(self.database.filters, entity)]
        if self._scope is not None:
            accepted, dropped = ModelIntrospection.describe(entity).accept(
                self._scope.expression
            )
            if not dropped:
                limits.append(sql_translator.where_clause(entity, accepted))
        told = [one for one in limits if one is not None]
        return and_(*told) if told else None

    def _where(
        self, model: type, expression: Expression | None
    ) -> ColumnElement[bool] | None:
        """A filter of the caller, accepted by the model, as the `WHERE` of a statement over it:
        what it crosses to is looked at as the caller reads it (`_readable`)."""
        return sql_translator.where_clause(model, expression, self._readable)

    def _in_scope(self, record: Any) -> bool:
        """Whether a record belongs to what this repository may see and write: its scope, with
        a value of the context (`FromContext`) read as the request's own, and the data filters
        of its database — a read by identity may answer from the session without a statement.
        """
        if self._scope is not None and not holds_for(record, self._scope.expression):
            return False
        return self.database.filters.admits(record)

    def _refuse_outside(self, record: Any) -> None:
        """A record outside the scope this repository was narrowed to, or outside a data filter
        of its database that guards writes, is refused — a repository writes and removes only
        what it can read."""
        if self._scope is not None and not holds_for(record, self._scope.expression):
            raise exceptions.ProgrammingError(
                f"{type(record).__name__} lies outside what this repository was narrowed to; "
                "it can neither be written nor removed here"
            )
        self.database.filters.check_write(record, False)

    def _refuse_read_only(self) -> None:
        """Any write inside a unit of work opened `read_only=True` is refused, before the
        engine is asked."""
        if self._transaction.read_only:
            raise exceptions.ProgrammingError(
                "this unit of work was opened read_only=True; nothing may be written in it"
            )

    @contextmanager
    def _session(self) -> Generator[Session]:
        """The session a call runs in: the bound one inside a unit of work, a fresh one
        otherwise. The fresh one commits when the call ends; the bound one commits when the
        unit of work does."""
        if self._bound is not None:
            yield self._bound
            return
        with self.database.session() as session:
            yield session
