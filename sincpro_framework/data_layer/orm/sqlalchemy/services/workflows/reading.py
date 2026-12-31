"""Every reading the repository answers: a criteria to a page, a count, a grouping, a pivot, an
export, a short question — and the relations a specification names, once per page."""

from collections.abc import Iterator, Sequence
from types import SimpleNamespace
from typing import Any, TypedDict, cast, overload

import sqlalchemy
from sqlalchemy import FromClause, Select, func, literal, literal_column, select
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql.expression import TextualSelect

from sincpro_framework.data_layer import exceptions
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.database import reads_only
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.mapping_registry import (
    mapping_registry,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services import (
    extension_typing,
    sql_translator,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.aggregation import (
    bucketed,
    filtered_groups,
    first_level_page,
    groups_counted,
    level_of,
    measure_columns,
    one_of,
    pivot_cells,
    refuse_texts_with_no_date,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.cascade import read_again
from sincpro_framework.data_layer.orm.sqlalchemy.services.event_mapping import (
    UNKNOWN_EVENT,
    UNREADABLE_SHOWN,
    readable_clause,
    readable_names,
    warn_unreadable,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.field_paths import (
    GroupingColumn,
    Joins,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.model_introspection import (
    ModelIntrospection,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.relation_resolver import (
    PreparedCriteria,
    RelationResolver,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.workflows.repository_state import (
    RepositoryState,
)
from sincpro_framework.ddd.criteria import (
    Bucket,
    Condition,
    CountMode,
    Criteria,
    GroupingLevel,
    Node,
    Pagination,
    Pivot,
    PivotCell,
    Sort,
    Specification,
)
from sincpro_framework.ddd.criteria.domain.criteria import every_match
from sincpro_framework.ddd.criteria.domain.pagination import WHOLE_READ_LIMIT
from sincpro_framework.ddd.entity import EventSourcedMixin
from sincpro_framework.ddd.entity.entity_collection import (
    Count,
    Dropped,
    EntityCollection,
    identity_name,
    identity_of,
    model_and_collection,
)
from sincpro_framework.ddd.entity.entity_meta import ambient_resolution
from sincpro_framework.ddd.repositories.fingerprint import fingerprint_of
from sincpro_framework.ddd.repositories.repository import refuse_locking
from sincpro_framework.sincpro_abstractions import DataTransferObject

DEFAULT_COUNT_CAP = 10_000


class RowLock(TypedDict, total=False):
    """How the rows of a read are held: what SQLAlchemy's `with_for_update` takes."""

    skip_locked: bool
    nowait: bool
    of: FromClause
    """The one table whose rows are held, of the ones the read joins."""


class Explained(DataTransferObject):
    """What a criteria will do, answered without doing it. See `Repository.explain`."""

    sql: str
    ordering: list[str] = []
    dropped: list[Dropped] = []
    relations: list[str] = []
    """The relation nodes that will be resolved, by path: `['author', 'author.books']`."""
    statements: int = 1
    """How many calls it will cost: the page, its count when one is asked, and one per
    relation node — whatever the number of rows."""


def _relations_named(
    model: type, specification: Specification | None, path: str = ""
) -> list[str]:
    """Every relation a specification expands, by path, in the order it will be resolved.

        in      {"author": {"specification": {"books": {}}}, "tags": {}}
        out     ['author', 'author.books', 'tags']

    Read off what the data mapper declared and not off a definition: at this point nothing has
    been resolved, so the other side's definition does not exist yet.
    """
    if specification is None:
        return []
    declared = mapping_registry.relations_of(model)
    named = []
    for name, node in specification.root.items():
        relation = declared.get(name)
        if relation is None:
            continue
        here = f"{path}{name}"
        named.append(here)
        named.extend(_relations_named(relation.related, node.specification, f"{here}."))
    return named


STATEMENT = "sincpro_statement"
"""The name a statement written by the caller is read under, as a subquery."""


def _a_read(statement: TextualSelect) -> TextualSelect:
    """The statement, if it is one read and nothing else; a refusal otherwise.

    A statement the caller wrote is run as it is, so a write or a row lock inside it would reach
    the database. The same rule that refuses writes inside a preview refuses them here.

        SELECT … FROM …                 →  the statement
        UPDATE … / SELECT … FOR UPDATE  →  ProgrammingError
        SELECT 1; DELETE …              →  ProgrammingError
    """
    if not reads_only(statement.element.text):
        raise exceptions.ProgrammingError(
            "a statement given to search_sql or query_page must be one read: it writes or locks rows"
        )
    return statement


class RowPage(DataTransferObject):
    """One page of a statement's rows, as a criteria asks for it: the rows as the statement
    returns them, where the next page starts, how many there are, and what of the criteria the
    statement could not answer."""

    rows: tuple[dict[str, Any], ...]
    cursor: str | None = None
    count: Count | None = None
    dropped: tuple[Dropped, ...] = ()


class Reading(RepositoryState):
    """Reads are generic because a filter is a filter: one `prepare` per criteria, one statement
    per page, relations resolved once for the whole page."""

    def prepare(self, model: type, criteria: Criteria) -> PreparedCriteria:
        """Everything a criteria becomes before any statement exists.

        in      Dataset, Criteria(selection={'field': 'row_count', 'operator': '>', 'value': '1000'})
        read    ModelIntrospection.describe(Dataset)                    fields, types, what is orderable
        accept  Condition(row_count, 1000, GT)       "1000" read as an integer
        out     PreparedCriteria(clause=dataset.row_count > 1000,
                                 order=(Sort(dataset_id, desc),), meta=Meta, dropped=[])
        """
        meta = ModelIntrospection.describe(model)
        expression, dropped = meta.accept(self._asked(model, meta, criteria))
        _, unanswerable = meta.accept_specification(criteria.specification)
        return PreparedCriteria(
            clause=readable_clause(model, self._where(model, expression)),
            order=meta.ordering(criteria.order),
            meta=meta,
            dropped=dropped + unanswerable,
        )

    def _unreadable(self, session: Session, model: type, criteria: Criteria) -> list[Dropped]:
        """What a read of an event base left out: rows its filter matches whose `name` no class
        of this process carries — reported once as `unknown_event`, and logged by name.

            in      LedgerEvent, a table holding a "t.ledger.v1.vanished" row
            out     [Dropped(field="name", reason="unknown_event")]

        Never an exception: one row a newer service wrote, or a class removed since, must not
        hide every other event of the context. Asked only of a mapped base: a subclass's read is
        already narrowed to its own names.
        """
        readable = readable_names(model)
        if readable is None:
            return []
        meta = ModelIntrospection.describe(model)
        expression, _ = meta.accept(self._asked(model, meta, criteria))
        name = cast(Any, model).wire_name
        statement = select(name).distinct().where(name.not_in(readable))
        clause = self._where(model, expression)
        if clause is not None:
            statement = statement.where(clause)
        unknown = list(session.scalars(statement.limit(UNREADABLE_SHOWN)))
        if not unknown:
            return []
        warn_unreadable(model, unknown)
        return [Dropped(field="name", reason=UNKNOWN_EVENT)]

    def _counted(
        self,
        session: Session,
        source: Any,
        clause: Any,
        criteria: Criteria,
        fetched: int | None,
    ) -> Count | None:
        """How many matched, at the cheapest price that still answers honestly.

            fetched=20, limit=20              →  Count(20, exact=True)     free, no query
            fetched=7, limit=20, skipping 40  →  Count(47, exact=True)     free, no query
            fetched=21, limit=20, 197 rows    →  Count(197, exact=True)    one capped count
            fetched=21, limit=20, 50k rows    →  Count(10000, exact=False) a floor, cost bounded
            count=NONE                        →  None

        `fetched` is how many rows the page read — one past its limit when more follow —, or
        `None` when no page was read: reading "no page" as "zero rows" would answer `0` to every
        bare count. A page nothing follows is the end of the set, so what is before it and what
        it holds are the total; past the end, or from a cursor, what is before is not known.
        `source` is what is counted: the model's table, or the subquery of a statement the
        caller wrote.
        """
        if criteria.count is CountMode.NONE:
            return None

        skipped = criteria.pagination.skipped()
        if (
            fetched is not None
            and fetched <= criteria.limit
            and criteria.cursor is None
            and (fetched or not skipped)
        ):
            return Count(value=skipped + fetched, exact=True)

        if criteria.count is CountMode.EXACT:
            statement = select(func.count()).select_from(source)
            if clause is not None:
                statement = statement.where(clause)
            return Count(value=session.scalar(statement) or 0, exact=True)

        seen = (
            session.scalar(sql_translator.capped_count(source, clause, DEFAULT_COUNT_CAP))
            or 0
        )
        return Count(value=min(seen, DEFAULT_COUNT_CAP), exact=seen <= DEFAULT_COUNT_CAP)

    def _claimed(
        self, session: Session, model: type, statement: Select[Any], lock: RowLock
    ) -> list[Any]:
        """The records of `statement`, their rows held from now on, each one as its row is.

            a seat this block had not read                        ->  read from its row
            read here at version 1, and sold by another since     ->  the same object, read again
                                                                      at version 2, its parts too
            … and changed here meanwhile, not saved               ->  StaleAggregate

        Context: a session answers a record it already holds without looking at its row. Claimed
        like that, a seat would be handed over as free after somebody else bought it.
        """
        statement = statement.with_for_update(**lock)
        mapper = sqlalchemy.inspect(model)
        if mapper.version_id_col is None:
            return list(session.scalars(statement))
        version = mapper.get_property_by_column(mapper.version_id_col).key
        rows = session.execute(statement.add_columns(mapper.version_id_col)).all()
        for record, stored in rows:
            if getattr(record, version) != stored:
                read_again(session, record)
        return [record for record, _ in rows]

    def _fetched(
        self,
        session: Session,
        model: type,
        statement: Select[Any],
        page: Pagination,
        lock: RowLock | None,
    ) -> tuple[list[Any], bool]:
        """The rows of a page, and whether more follow.

            limit 20           LIMIT 21                         the extra row says there is more
            limit 20, locked   LIMIT 20 FOR UPDATE              exactly the page is held; one that
                               SELECT 1 … OFFSET 20 LIMIT 1     came back full asks for the next

        Context: what a locked read fetches is held until the commit. A row past the page is held
        by a caller who never sees it: the worker beside this one would find the queue empty, and
        the second buyer no seat, with rows nobody is working on.
        """
        skipped = page.skipped()
        started = statement.offset(skipped) if skipped else statement
        if lock is None or not page.limit:
            rows = list(session.scalars(started.limit(page.limit + 1)))
            return rows[: page.limit], len(rows) > page.limit
        rows = self._claimed(session, model, started.limit(page.limit), lock)
        if len(rows) < page.limit:
            return rows, False
        following = (
            statement.with_only_columns(literal_column("1"), maintain_column_froms=True)
            .order_by(None)
            .offset(skipped + page.limit)
            .limit(1)
        )
        return rows, session.scalar(following) is not None

    def _collected(
        self,
        session: Session,
        model: type,
        holder: type,
        criteria: Criteria,
        prepared: PreparedCriteria,
        items: list[Any],
        count: Count | None,
        cursor: str | None = None,
    ) -> EntityCollection[Any]:
        """The records of a page as the collection `holder`, with the relations the specification
        names — each read once for all of them — and with what was dropped."""
        meta, dropped = prepared.meta, prepared.dropped
        if criteria.specification is not None:
            resolver = RelationResolver(self.prepare, session)
            meta = resolver.resolve(model, items, criteria.specification, meta)
            dropped = [*dropped, *resolver.dropped]
        return holder(
            items=tuple(items),
            cursor=cursor,
            count=count,
            dropped=(*dropped, *self._unreadable(session, model, criteria)),
            meta=meta,
        )

    def _page(
        self,
        session: Session,
        model: type,
        holder: type,
        statement: Select[Any],
        criteria: Criteria,
        prepared: PreparedCriteria,
        source: Any = None,
        lock: RowLock | None = None,
    ) -> EntityCollection[Any]:
        """Runs a prepared statement and wraps what comes back with honest metadata.

            limit   20
            fetch   21 rows                     one past the limit
            read    20                          the extra one only says there is more
            out     EntityCollection(items=20, cursor=<of row 20>, count=Count(197, exact=True))

        The last row of the page is what the cursor is minted from. `source` is what the count
        reads, when the rows come from a statement rather than the model's table; `lock` is how
        the rows of the page are held (`_fetched`).
        """
        page = criteria.pagination
        rows, has_more = self._fetched(session, model, statement, page, lock)
        extension_typing.refuse_another_class(model, rows)
        items = [self._read(row) for row in rows]
        count = self._counted(
            session,
            source if source is not None else model,
            prepared.clause,
            criteria,
            len(rows) + has_more,
        )
        cursor = page.next_from(items[-1], prepared.order) if has_more and items else None
        return self._collected(
            session, model, holder, criteria, prepared, items, count, cursor
        )

    def _statement_from(
        self, model: type, criteria: Criteria, prepared: PreparedCriteria
    ) -> Select[Any]:
        """The select a prepared criteria becomes.

        in      Dataset, a criteria at the cursor "eyJ…" paging by 20, its prepared parts
        out     SELECT dataset.* FROM dataset
                WHERE dataset.row_count > 1000 AND (dataset_id) < ('ds_01a0…')
                ORDER BY dataset.dataset_id DESC
        """
        statement = select(model)
        if prepared.clause is not None:
            statement = statement.where(prepared.clause)

        # Where the page starts is the PAGINATION's answer, not a cursor's: which strategy is
        # in play is its business. With `Cursor` it is the "past that row" condition; with
        # `Offset` there is no condition and rows are skipped instead, in `_page`.
        resume = sql_translator.resume_clause(model, criteria.pagination, prepared.order)
        if resume is not None:
            statement = statement.where(resume)

        return statement.order_by(*sql_translator.order_clauses(model, prepared.order))

    def statement(self, target: type, criteria: Criteria) -> Select[Any]:
        """The escape hatch: this criteria as an ordinary `Select`, to take further.

            in      Dataset, Criteria(selection={'field': 'row_count', 'operator': '>', 'value': 1000},
                                      pagination=Pagination(limit=20))
            out     SELECT dataset.* FROM dataset
                    WHERE dataset.row_count > 1000
                    ORDER BY dataset.dataset_id DESC

        The keyset is already applied when the criteria carries a cursor. Hand the result to
        `run` to get the usual envelope back.

        >>> stmt = self.repository.statement(Dataset, criteria).add_columns(func.row_number().over())
        >>> page = self.repository.run(Dataset, stmt, criteria)
        """
        model, _ = model_and_collection(target)
        return self._statement_from(model, criteria, self.prepare(model, criteria))

    @overload
    def run[C: EntityCollection[Any]](
        self, target: type[C], statement: Select[Any], criteria: Criteria
    ) -> C: ...

    @overload
    def run[T](
        self, target: type[T], statement: Select[Any], criteria: Criteria
    ) -> EntityCollection[T]: ...

    def run(self, target: type, statement: Select[Any], criteria: Criteria) -> Any:
        """A statement built elsewhere — through `statement()` — executed and wrapped.

            in      Dataset, <a Select>, the criteria it was built from
            out     EntityCollection(items=…, cursor=…, count=…, dropped=…)

        The criteria comes back because the count and the cursor are read from it, not from
        the statement.
        """
        model, holder = model_and_collection(target)
        prepared = self.prepare(model, criteria)
        with self._session() as session:
            return self._page(session, model, holder, statement, criteria, prepared)

    def fingerprint(self, target: type, criteria: Criteria | None = None) -> str:
        """Context: the scope this repository was narrowed by and the data filters of its
        database, with this request's values, are part of the key — so two tenants never share
        one."""
        model, _ = model_and_collection(target)
        filtered = self.database.filters.criteria_for(model)
        scope = self._scope
        if filtered is not None:
            scope = filtered if scope is None else scope.merged_with(filtered)
        return fingerprint_of(model, criteria or Criteria(), scope)

    @overload
    def search[C: EntityCollection[Any]](
        self,
        target: type[C],
        criteria: Criteria | None = None,
        for_update: bool = False,
        skip_locked: bool = False,
        nowait: bool = False,
    ) -> C: ...

    @overload
    def search[T](
        self,
        target: type[T],
        criteria: Criteria | None = None,
        for_update: bool = False,
        skip_locked: bool = False,
        nowait: bool = False,
    ) -> EntityCollection[T]: ...

    def search(
        self,
        target: type,
        criteria: Criteria | None = None,
        for_update: bool = False,
        skip_locked: bool = False,
        nowait: bool = False,
    ) -> Any:
        """The page this criteria asks for, with its cursor, its count and what was dropped.

            in      Dataset, Criteria(selection={'field': 'row_count', 'operator': '>', 'value': 1000},
                                      pagination=Pagination(limit=20))
            steps   prepare once  →  build the select  →  one session  →  page + count
            out     EntityCollection(20 records of 197, more)

        `for_update` locks the page's rows, and no other, until the unit of work commits — a
        worker that takes a batch of pending items and marks them taken. See `get`.

        >>> self.repository.search(Dataset, Criteria(pagination=Pagination(limit=20), order=Sort.parse("-registered_at")))
        EntityCollection(20 records of 197, more)
        >>> self.repository.search(Dataset)                      # no criteria: first page of everything
        EntityCollection(50 records of 197, more)

        1. No criteria is the first page of everything; the lock asked for is checked — only
           inside `context()`, never both `skip_locked` and `nowait`.
        2. The model and the collection it answers as; the criteria prepared once — clause,
           ordering, definition, what was dropped.
        3. A grouping with a page of rows asked: the first rows of every group
           (`_partitioned_page`), read in one session. A page of no rows reads none, so it takes
           the plain path, which still counts them.
        4. Otherwise the select built from what was prepared.
        Final: in one session, the page read — its rows locked when asked (`_fetched`) — and
        counted, answered as the collection `target` names.
        """
        criteria = criteria or Criteria()
        model, holder = model_and_collection(target)
        lock = self._locking(model, for_update, skip_locked, nowait)

        # Prepared once and carried: going through the public `statement()` and `run()` would
        # describe the model, coerce the values and prune the expression twice per search.
        prepared = self.prepare(model, criteria)
        if criteria.grouping.asked and criteria.pagination.asked and criteria.limit:
            with self._session() as session:
                return self._searched(
                    target,
                    self._partitioned_page(session, model, holder, criteria, prepared, lock),
                )
        statement = self._statement_from(model, criteria, prepared)
        with self._session() as session:
            return self._searched(
                target,
                self._page(session, model, holder, statement, criteria, prepared, lock=lock),
            )

    def search_sql(
        self, target: type, statement: TextualSelect, criteria: Criteria | None = None
    ) -> Any:
        """A page of `target` read from a statement the caller wrote — the join or the subquery
        the framework does not build — with the criteria applied over it exactly as `search`
        applies one: its filter, its order, its cursor, its count.

            statement   text("SELECT t.thing_id, t.name, … FROM thing t JOIN …")
                        .columns(*thing_table.c, column("label", Text))
            in          Thing, Criteria(selection=Condition("label", LIKE, "imp"),
                                        pagination=Pagination(limit=20))
            out         EntityCollection(20 Things of the rows that match, cursor, count)

        1. The statement checked to be one read, and described: the model's fields — which it
           has to return under their names — and each other column it returns, by its type.
        2. The criteria read as `search` reads it: the repository's scope and the archived
           added, each value read as its field's type, the dynamic values resolved, what the
           statement cannot answer dropped and reported; the ordering with the identity as the
           tiebreaker.
        3. The filter, the cursor and the order written over the statement's columns; every value
           bound as a parameter. A filter over a relation is refused: a statement has none.
        Final: the rows read as the model in one session, counted over the same statement.
        """
        criteria = criteria or Criteria()
        model, holder = model_and_collection(target)
        source = _a_read(statement).subquery(STATEMENT)
        meta = ModelIntrospection.describe_statement(statement, model)
        expression, dropped = meta.accept(self._asked(model, meta, criteria))
        _, unanswerable = meta.accept_specification(criteria.specification)
        clause = sql_translator.statement_clause(source, expression)
        sorts = meta.ordering(criteria.order)

        page = select(aliased(model, source))
        if clause is not None:
            page = page.where(clause)
        resume = sql_translator.resume_over(
            lambda field: source.c[field], criteria.pagination, sorts, meta
        )
        if resume is not None:
            page = page.where(resume)
        page = page.order_by(
            *sql_translator.order_over(lambda field: source.c[field], sorts, meta)
        )

        with self._session() as session:
            return self._searched(
                target,
                self._page(
                    session,
                    model,
                    holder,
                    page,
                    criteria,
                    PreparedCriteria(clause, sorts, meta, dropped + unanswerable),
                    source=source,
                ),
            )

    def query_page(
        self, statement: TextualSelect, identity: str, criteria: Criteria | None = None
    ) -> RowPage:
        """A page of the rows a statement returns — a report, with no entity to read them as.
        The criteria's fields are the statement's columns, read as `search` reads a model's; its
        ordering ends on `identity`, so the cursor names one row.

            statement   text("SELECT o.id, c.name, o.total FROM …")
                        .columns(column("id", Text), column("name", Text), column("total", Numeric))
            in          "id", Criteria(order=Sort.parse("-total"), pagination=Pagination(limit=50))
            out         RowPage(rows=50 dicts, cursor, count, dropped)

        1. The statement checked to be one read, and described column by column, the identity
           among them.
        2. The criteria read as `search` reads one — the repository's scope added, values read as
           their column's type, dynamic values resolved, what it cannot answer dropped — and the
           ordering with the identity appended.
        3. The rows, one past the limit to know whether a next page exists, and the count.
        Final: the rows as dicts, with where the next page starts, how many there are and what
        was dropped.
        """
        criteria = criteria or Criteria()
        source = _a_read(statement).subquery(STATEMENT)
        meta = ModelIntrospection.describe_statement(statement, None, identity)
        expression, dropped = meta.accept(self._asked(None, meta, criteria))
        clause = sql_translator.statement_clause(source, expression)
        sorts = meta.ordering(criteria.order)

        query = select(*source.c)
        if clause is not None:
            query = query.where(clause)
        resume = sql_translator.resume_over(
            lambda field: source.c[field], criteria.pagination, sorts, meta
        )
        if resume is not None:
            query = query.where(resume)
        query = query.order_by(
            *sql_translator.order_over(lambda field: source.c[field], sorts, meta)
        )

        page = criteria.pagination
        if page.skipped():
            query = query.offset(page.skipped())
        with self._session() as session:
            fetched = session.execute(query.limit(page.limit + 1)).mappings().all()
            rows = [dict(row) for row in fetched[: page.limit]]
            cursor = (
                page.next_from(SimpleNamespace(**rows[-1]), sorts)
                if len(fetched) > page.limit and rows
                else None
            )
            count = self._counted(session, source, clause, criteria, len(fetched))
        return RowPage(rows=tuple(rows), cursor=cursor, count=count, dropped=tuple(dropped))

    def _partitioned_page(
        self,
        session: Session,
        model: type,
        holder: type,
        criteria: Criteria,
        prepared: PreparedCriteria,
        lock: RowLock | None,
    ) -> EntityCollection[Any]:
        """`grouping` with a page: the first `limit` rows of EVERY group, not of the set.

            in      Run, Criteria(selection=dataset_id in (…), order=-started_at,
                                  pagination=Pagination(limit=5),
                                  grouping=Grouping(group_by=(GroupingLevel(field="dataset_id"),)))
            out     up to five runs per dataset, ordered inside each, one statement

        This is what the other side of a relation resolved through a bus receives, so that no
        parent starves the others of a shared page. The count is the number of rows returned,
        exact; there is no cursor, because a page per group continues inside each group. Only the
        rows of the groups that are answered are read: the ones on the page of the first level
        (`first_level_page`), and at every level the ones the filter over the groups leaves
        (`filtered_groups`).

        `lock` holds those rows and no other, once each group's first are known: an engine locks
        nothing through a window. One another block holds is waited for, or left out with
        `skip_locked` — the next of its group does not take its place.
        """
        clause, sorts = prepared.clause, prepared.order
        dialect = self.database.engine.dialect.name
        timezone = ambient_resolution().timezone
        joins = Joins(model, self._readable)
        grouping = criteria.grouping
        columns = [
            GroupingColumn.of(joins, level, dialect, timezone) for level in grouping.group_by
        ]
        refuse_texts_with_no_date(session, joins, columns, clause)
        keys = [
            column.key.label(f"{sql_translator.GROUP_KEY}{index}")
            for index, column in enumerate(columns)
        ]
        position = (
            func.row_number()
            .over(
                partition_by=[column.key for column in columns],
                order_by=sql_translator.order_clauses(model, sorts),
            )
            .label(sql_translator.POSITION)
        )
        answered = {
            f"{sql_translator.GROUP_NAME}{index}": groups
            for index, groups in enumerate(
                filtered_groups(joins, columns, grouping, clause, dialect)
                if grouping.where_measures is not None
                else ()
            )
        }
        names = [group.label(name) for name, (group, _) in answered.items()]
        inner = joins.joined(select(model, *keys, *names, position).select_from(model))
        if clause is not None:
            inner = inner.where(clause)
        if grouping.pagination is not None:
            on_page = first_level_page(
                session, model, grouping, clause, dialect, self._readable
            )
            inner = inner.where(one_of(columns[0].key, on_page))
        ranked = inner.subquery()
        alias = aliased(model, ranked, adapt_on_names=True)
        statement = (
            select(alias)
            .where(
                ranked.c[sql_translator.POSITION] <= criteria.limit,
                *(ranked.c[name].in_(groups) for name, (_, groups) in answered.items()),
            )
            .order_by(
                *(ranked.c[key.name].asc().nulls_first() for key in keys),
                ranked.c[sql_translator.POSITION],
            )
        )
        found = list(session.scalars(statement))
        extension_typing.refuse_another_class(model, found)
        if lock is not None:
            identity = sql_translator.column_attribute(model, identity_name(model))
            among = select(model).where(identity.in_([identity_of(one) for one in found]))
            among = among.order_by(identity)  # in one order, so two blocks never wait crossed
            if clause is not None:
                among = among.where(clause)  # one that was waited for may not match any more
            held = {id(one) for one in self._claimed(session, model, among, lock)}
            found = [one for one in found if id(one) in held]
        items = [self._read(one) for one in found]
        count = Count(value=len(items), exact=True)
        return self._collected(session, model, holder, criteria, prepared, items, count)

    @overload
    def fetch_all[C: EntityCollection[Any]](
        self, target: type[C], criteria: Criteria | None = None
    ) -> C: ...

    @overload
    def fetch_all[T](
        self, target: type[T], criteria: Criteria | None = None
    ) -> EntityCollection[T]: ...

    def fetch_all(self, target: type, criteria: Criteria | None = None) -> Any:
        """Every record the criteria matches, as one complete collection.

            in      Dataset, Criteria(selection=…)
            walk    1 000 records at a time, more when its `limit` is larger, none counted
            out     EntityCollection(1 240 records of 1 240)    exact count, no cursor

        Ordered as `search` orders them; no page and no cursor, whatever the criteria asks. The
        way to hand a bounded set to the in-memory algebra: `sum_by`, `grouped` and the set
        operations answer about everything. For a set that does not fit in memory, `stream` is
        the door — one page at a time.
        """
        criteria = criteria or Criteria()
        page = Pagination(limit=max(criteria.limit, WHOLE_READ_LIMIT))
        pages = list(self.stream(target, every_match(criteria, page)))
        _, holder = model_and_collection(target)
        items = tuple(record for page in pages for record in page.items)
        return holder(
            items=items,
            count=Count(value=len(items), exact=True),
            dropped=pages[0].dropped,
            meta=pages[0].meta,
        )

    @overload
    def stream[C: EntityCollection[Any]](
        self, target: type[C], criteria: Criteria | None = None
    ) -> Iterator[C]: ...

    @overload
    def stream[T](
        self, target: type[T], criteria: Criteria | None = None
    ) -> Iterator[EntityCollection[T]]: ...

    def stream(self, target: type, criteria: Criteria | None = None) -> Iterator[Any]:
        """Every page this criteria matches, one after the other, following the cursors.

            for page in self.repository.stream(Dataset, Criteria(pagination=Pagination(limit=500))):
                export(page)

        The way to walk a whole result set without holding it: each page is fetched when the
        loop reaches it, and a row inserted mid-walk neither repeats nor hides another —
        which is what the cursor buys. Under an `Offset` there is no cursor and the one page
        asked for is the whole walk.
        """
        criteria = criteria or Criteria()
        while True:
            page = self.search(target, criteria)
            yield page
            if page.cursor is None:
                return
            criteria = criteria.resuming_from(page.cursor)

    def _locking(
        self, model: type, for_update: bool, skip_locked: bool, nowait: bool
    ) -> RowLock | None:
        """How the rows of a read are locked, or `None` when they are not.

            for_update=True                     ->  {}                       FOR UPDATE
            for_update=True, skip_locked=True   ->  {"skip_locked": True}    … SKIP LOCKED
            a consolidated class                ->  {"of": move}             … OF move
            nothing asked                       ->  None

        One nobody could hold as it was asked is refused (`refuse_locking`). A consolidated class
        reads its extensions through outer joins, and an engine locks no row that may not be there:
        the core's is held, the one every write of the record goes through.
        """
        refuse_locking(for_update, skip_locked, nowait, in_unit=self._bound is not None)
        if not for_update:
            return None
        lock: RowLock = {}
        if skip_locked:
            lock["skip_locked"] = True
        if nowait:
            lock["nowait"] = True
        if model in extension_typing.CONSOLIDATED:
            lock["of"] = sqlalchemy.inspect(model).primary_key[0].table
        return lock

    def _one(self, session: Session, model: type, identity: Any, lock: RowLock | None) -> Any:
        """The row of `identity`, through the session's identity map unless it is claimed — or,
        for a mapped event base, through a select narrowed to the names this process can read, so
        a row no class is named like answers `None` instead of failing the read."""
        readable = readable_names(model)
        if readable is None and lock is None:
            found = session.get(model, identity)
            if found is not None:
                return found
            row = sqlalchemy.inspect(model).identity_key_from_primary_key((identity,))
            if session.identity_map.get(row) is None:
                return None
            # In hand as another class of its row, which says below whether it is this one too.
        key = sql_translator.column_attribute(model, identity_name(model))
        statement = select(model).where(key == identity)
        if readable is not None:
            statement = statement.where(cast(Any, model).wire_name.in_(readable))
        if lock is None:
            return session.scalars(statement).first()
        return next(iter(self._claimed(session, model, statement, lock)), None)

    def _rebuilt(self, model: type[EventSourcedMixin], identity: Any) -> Any:
        """An event-sourced entity: its events, in the order of its versions, applied.

        An event of its history that no class of this process is named like is refused, naming
        the entity: applying the others without it would answer a state that never existed.
        """
        about = Criteria(
            selection=Node.combined(
                Condition(field="entity_type", value=model.__name__),
                Condition(field="entity_id", value=identity),
            ),
            order=Sort.parse("id"),
        )
        history = self.fetch_all(model.event_base, about)
        if any(one.reason == UNKNOWN_EVENT for one in history.dropped):
            raise exceptions.ProgrammingError(
                f"{model.__name__} {identity} has an event no class of this process is named "
                "like; its state cannot be rebuilt without it — import or restore that event class"
            )
        events = list(history.items)
        found = model.rebuilt(identity, events)
        return None if found is None else self._read(found)

    def get[T](
        self,
        target: type[T],
        identity: Any,
        for_update: bool = False,
        skip_locked: bool = False,
        nowait: bool = False,
        detail: Criteria | None = None,
    ) -> T | None:
        """One record by its identity, or `None` when there is none — archived or not: asked by
        its identity, a record is never skipped for being archived.

            in      Dataset, "ds_01a0…"    →  out  Dataset(ds_01a0…, 'labs')
            in      Dataset, "ds_09ff…"    →  out  Dataset(ds_09ff…, archived_at=…)
            in      Dataset, "gone"        →  out  None

        The read a use case does before it decides: what it gets back is the aggregate as
        stored, ready to be changed and handed to `save`. `detail` names the relations to
        resolve onto that one record (`detail_of(Model)`); the answer is still the record.

        `for_update` takes the row lock until the unit of work commits — for the process
        that claims an item so no other worker takes it. `skip_locked` steps over rows
        another worker already holds instead of waiting; `nowait` fails at once with
        `TimedOut`. SQLite has no row locks and ignores all three.

        1. An event-sourced aggregate is rebuilt from its events instead of read from a row.
        2. The lock asked for is checked, as for `search`.
        3. In one session, the row by its identity — `None` when there is none or when it is
           outside the repository's scope.
        4. The record read as the caller sees it (`_read`).
        5. With `detail`, the relations it names resolved onto that one record.
        Final: the record, or `None`.
        """
        model, _ = model_and_collection(target)
        if isinstance(model, type) and issubclass(model, EventSourcedMixin):
            return self._rebuilt(model, identity)
        lock = self._locking(model, for_update, skip_locked, nowait)
        with self._session() as session:
            found = self._one(session, model, identity, lock)
            if found is None or not self._in_scope(found):
                return None
            extension_typing.refuse_another_class(model, [found])
            read = self._read(found)
            if detail is not None and detail.specification is not None and read is not None:
                RelationResolver(self.prepare, session).resolve(
                    model, [read], detail.specification, self.prepare(model, detail).meta
                )
        return cast(Any, read)

    @overload
    def browse[C: EntityCollection[Any]](self, target: type[C], ids: Sequence[Any]) -> C: ...

    @overload
    def browse[T](self, target: type[T], ids: Sequence[Any]) -> EntityCollection[T]: ...

    def browse(self, target: type, ids: Sequence[Any]) -> Any:
        """Records by identity, answered in the order the ids were given.

            in      Dataset, ["ds_5", "ds_1", "gone"]
            fetch   one statement, WHERE dataset_id IN (…)
            out     EntityCollection([ds_5, ds_1])        ids that no longer exist are skipped

        Positional because a caller resolving a relation holds a list and needs it back in
        that order, not in whatever order the database felt like.
        """
        model, holder = model_and_collection(target)
        meta = ModelIntrospection.describe(model)
        if not ids:
            return self._searched(target, holder(meta=meta))

        column = getattr(model, meta.identity)
        with self._session() as session:
            rows = session.scalars(select(model).where(column.in_(list(ids)))).all()
            extension_typing.refuse_another_class(model, rows)
            found = {
                getattr(record, meta.identity): self._read(record)
                for record in rows
                if self._in_scope(record)
            }
        return self._searched(
            target, holder(items=tuple(found[one] for one in ids if one in found), meta=meta)
        )

    def count(self, target: type, criteria: Criteria | None = None) -> Count:
        """How many match, capped unless the criteria asked for the exact number.

            in      Dataset, Criteria(selection={'field': 'row_count', 'operator': '>', 'value': 1000})
            out     Count(value=118, exact=True)

        No page is fetched here, so the free shortcut in `_counted` does not apply.
        """
        criteria = criteria or Criteria()
        model, _ = model_and_collection(target)
        clause = self.prepare(model, criteria).clause
        with self._session() as session:
            return self._counted(session, model, clause, criteria, None) or Count(
                value=0, exact=True
            )

    def group_by(
        self, target: type, by: Sequence[str], criteria: Criteria | None = None
    ) -> list[dict[str, Any]]:
        """Counts per bucket over the whole result set — the question a facet asks.

            in      Dataset, ["produced_by"]
            out     SELECT produced_by, count(*) FROM dataset GROUP BY produced_by
                    [{'produced_by': 'run_…', 'count': 1}, {'produced_by': None, 'count': 163}]

        Rows are deliberately not returned: opening a bucket is an ordinary search with the
        bucket's values added to the criteria, so it pages inside the bucket. Not
        `EntityCollection.grouped`, which buckets a page.

        1. Refused with no field to group by.
        2. Each field checked on the model's definition; the criteria prepared into its
           clause.
        3. One statement: the fields' columns and `count(*)`, over the rows the clause selects,
           grouped by those columns and ordered by their values — a choice where it is declared —,
           the empty value last on every engine.
        Final: one dict per bucket — each field's value and its `count`.
        """
        if not by:
            raise exceptions.InvalidCriteria(
                "group_by needs at least one field; grouping by nothing answers one bucket "
                "holding everything, which is a count and not a grouping"
            )

        criteria = criteria or Criteria()
        model, _ = model_and_collection(target)
        meta = ModelIntrospection.describe(model)
        choices = [meta.field(field).choices for field in by]

        clause = self.prepare(model, criteria).clause
        columns = [sql_translator.column_attribute(model, field) for field in by]
        statement = select(*columns, func.count().label("count")).select_from(model)
        if clause is not None:
            statement = statement.where(clause)
        statement = statement.group_by(*columns).order_by(
            *(
                one.asc().nulls_last()
                for column, declared in zip(columns, choices)
                for one in sql_translator.value_order(column, declared)
            )
        )

        with self._session() as session:
            rows = session.execute(statement).all()
        return [dict(zip(by, row[:-1])) | {"count": row[-1]} for row in rows]

    def group_by_levels(self, target: type, criteria: Criteria | None = None) -> list[Bucket]:
        """The result set split by what its rows share — the question a facet asks.

            in      Dataset, Criteria(grouping={"group_by": [{"field": "produced_by"}],
                                                "measures": {"rows": ["sum", "row_count"]}})
            out     [Bucket(produced_by, 'run_01a0…', 1, {'rows': 400}, criteria=…),
                     Bucket(produced_by, None, 187, {'rows': 4012933}, criteria=…)]

        Records are deliberately not returned: opening a bucket is an ordinary search with
        `bucket.criteria`, so it pages inside the bucket like any other reading.

        >>> by_run = Grouping(group_by=(GroupingLevel(field="produced_by"),))
        >>> for one in self.repository.group_by_levels(Dataset, Criteria(grouping=by_run)):
        ...     page = self.repository.search(Dataset, one.criteria)      # that bucket's rows
        """
        criteria = criteria or Criteria()
        if not criteria.grouping.asked:
            raise exceptions.InvalidCriteria(
                "grouping by nothing answers one bucket holding everything, which is a count "
                "and not a grouping; name at least one field in criteria.grouping"
            )

        model, _ = model_and_collection(target)
        with self._session() as session:
            clause = self.prepare(model, criteria).clause
            return bucketed(
                session,
                model,
                criteria,
                criteria.grouping,
                clause,
                self.database.engine.dialect.name,
                self._readable,
            )

    def count_groups(self, target: type, criteria: Criteria) -> int:
        """How many groups the first level of the criteria's grouping makes, counted by the
        database in one statement — `Analyzes.count_groups`.

            in      Member, Criteria(grouping={"group_by": [{"field": "surname"}]})
            out     812

        Context: a first level that fills lists groups with no rows, which only building them
        places, so then they are built and counted.
        """
        first = criteria.grouping.first_level()
        if first.group_by[0].fill:
            whole = Criteria(selection=criteria.selection, grouping=first)
            return len(self.group_by_levels(target, whole))
        model, _ = model_and_collection(target)
        with self._session() as session:
            clause = self.prepare(model, criteria).clause
            return groups_counted(
                session,
                model,
                first,
                clause,
                self.database.engine.dialect.name,
                self._readable,
            )

    def measures(
        self, target: type, criteria: Criteria | None = None, **measures: Any
    ) -> dict[str, Any]:
        """Folds over the whole result set, each named by the caller.

            in      Dataset, None, rows=("sum", "row_count"), biggest=("max", "size_bytes")
            build   SELECT sum(row_count) AS rows, max(size_bytes) AS biggest FROM dataset
            out     {'rows': 4012933, 'biggest': 151487508}

        A measure is `{function, field}` or the pair `("sum", "row_count")` — the same thing a
        criteria carries, read by the same `Measure.read` — and the names are the caller's, so a
        response reads as what was asked rather than `count_1`.

        This is where a `EntityCollection` sends anyone who tried to measure a page.

        1. Refused with no measure.
        2. The criteria prepared into its clause.
        3. One statement: each measure as its labelled aggregate (`measure_columns` —
           percentiles refused on SQLite), over the rows the clause selects.
        Final: the one row it answers, by the caller's names.
        """
        if not measures:
            raise exceptions.InvalidCriteria(
                "measures needs at least one measure, e.g. rows=('sum', 'row_count')"
            )

        criteria = criteria or Criteria()
        model, _ = model_and_collection(target)
        meta = ModelIntrospection.describe(model)
        clause = self.prepare(model, criteria).clause

        statement = select(
            *measure_columns(model, meta, measures, self._dialect())
        ).select_from(model)
        if clause is not None:
            statement = statement.where(clause)
        with self._session() as session:
            row = session.execute(statement).one()
        return dict(zip(measures, row))

    # ------------------------------------------------------------------ the short readings
    def exists(self, target: type, criteria: Criteria | None = None) -> bool:
        """Whether anything at all matches, without counting or fetching.

            in      Account, Criteria(selection=Condition(field="code", value="1010"))
            out     True                       SELECT 1 … LIMIT 1

        The cheapest question there is: a guard before a write, a badge on a screen.
        """
        criteria = criteria or Criteria()
        model, _ = model_and_collection(target)
        clause = self.prepare(model, criteria).clause
        statement = select(literal(1)).select_from(model).limit(1)
        if clause is not None:
            statement = statement.where(clause)
        with self._session() as session:
            return session.scalar(statement) is not None

    def pluck(self, target: type, field: str, criteria: Criteria | None = None) -> list[Any]:
        """One column of everything the criteria matches, without building a record.

            in      Line, "account_id", Criteria(selection=…)
            out     ['01a0…', '01a0…', …]          SELECT account_id FROM line WHERE …

        Over the whole result set and not over a page, like `count` and `measures`: a column of
        values is what fills a select, seeds a `browse` or feeds an in-memory join, and a page
        of it would be an accident.
        """
        criteria = criteria or Criteria()
        model, _ = model_and_collection(target)
        prepared = self.prepare(model, criteria)
        prepared.meta.field(field)
        statement = select(sql_translator.column_attribute(model, field)).select_from(model)
        if prepared.clause is not None:
            statement = statement.where(prepared.clause)
        with self._session() as session:
            return list(
                session.scalars(
                    statement.order_by(*sql_translator.order_clauses(model, prepared.order))
                )
            )

    def distinct(
        self, target: type, field: str, criteria: Criteria | None = None
    ) -> list[Any]:
        """The values one column actually holds, each once, in the order the groups of that field
        come in — a choice where it is declared — and the empty one last.

            in      Line, "entry_state"     →  out  ['draft', 'posted', None]

        What a filter's select offers, answered by the database rather than by a list somebody
        maintains in step with it by hand.
        """
        criteria = criteria or Criteria()
        model, _ = model_and_collection(target)
        prepared = self.prepare(model, criteria)
        column = sql_translator.column_attribute(model, field)
        order = sql_translator.value_order(column, prepared.meta.field(field).choices)
        statement = (
            select(column)
            .select_from(model)
            .group_by(column)
            .order_by(*(one.asc().nulls_last() for one in order))
        )
        if prepared.clause is not None:
            statement = statement.where(prepared.clause)
        with self._session() as session:
            return list(session.scalars(statement))

    def export(
        self,
        target: type,
        criteria: Criteria | None = None,
        specification: Specification | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Every record the criteria matches, as dictionaries, one page at a time.

            for row in self.repository.export(Line, criteria, mask):
                writer.writerow(row)

        A walk and not a list: a report over a year of lines must not be held in memory to be
        written. A `limit` asked is how many are held at once, 1 000 otherwise; every match is
        written all the same. Python values, not JSON — see `EntityCollection.to_records`.
        """
        criteria = criteria or Criteria()
        mask = specification if specification is not None else criteria.specification
        asked = criteria.limit if criteria.pagination.asked else 0
        whole = every_match(criteria, Pagination(limit=asked or WHOLE_READ_LIMIT))
        for page in self.stream(target, whole):
            yield from page.to_records(mask)

    # ------------------------------------------------------------------ the whole picture
    def pivot(
        self,
        target: type,
        rows: Sequence[str | GroupingLevel],
        columns: Sequence[str | GroupingLevel],
        criteria: Criteria | None = None,
        **measures: Any,
    ) -> Pivot:
        """Groups crossed by groups: a table with folded cells and its margins.

            in      Line, rows=["journal_id"], columns=["posted_at:month"], debit=("sum", "debit")
            out     Pivot(rows=[['SAL'], …], columns=[['2026-01'], …], cells=[…],
                          row_margin=[…], column_margin=[…], total=PivotCell(count=75087, …))

        Four statements, whatever the size: the cells, the row margin, the column margin and
        the grand total. The margins are folded in the database and never added up from the
        cells, because an average of averages is not an average and a `min` of `min`s is only
        right by luck.

        >>> matrix = self.repository.pivot(
        ...     Line, ["journal_id"], ["posted_at:month"], debit=("sum", "debit")
        ... )
        >>> matrix.cell(["SAL"], ["2026-01"]).measures["debit"]
        Decimal('18240.50')

        1. Refused unless each axis names at least one field.
        2. The criteria prepared into its clause; each axis read as levels (`"field:grain"`, a
           path as `"customer.country"`).
        3. The measures as labelled aggregates, and each level as its grouping column for
           this dialect, on the call's clock, with the joins its path needs (`GroupingColumn`).
        4. In one session, four `GROUP BY`s: both axes (the cells), the rows alone, the
           columns alone, and neither (the total).
        Final: the pivot — its row and column headers taken from the margins, and a total of
        empty measures when nothing matched.
        """
        if not rows or not columns:
            raise exceptions.InvalidCriteria(
                "a pivot needs a field on each axis; one axis alone is a grouping"
            )
        criteria = criteria or Criteria()
        model, _ = model_and_collection(target)
        prepared = self.prepare(model, criteria)
        clause = prepared.clause
        dialect = self.database.engine.dialect.name
        timezone = ambient_resolution().timezone
        joins = Joins(model, self._readable)
        folded = measure_columns(model, prepared.meta, measures, self._dialect())
        row_levels = [
            GroupingColumn.of(joins, level_of(one), dialect, timezone) for one in rows
        ]
        column_levels = [
            GroupingColumn.of(joins, level_of(one), dialect, timezone) for one in columns
        ]

        with self._session() as session:
            refuse_texts_with_no_date(session, joins, [*row_levels, *column_levels], clause)
            cells = pivot_cells(
                session, joins, clause, row_levels, column_levels, folded, measures
            )
            row_margin = pivot_cells(session, joins, clause, row_levels, [], folded, measures)
            column_margin = pivot_cells(
                session, joins, clause, [], column_levels, folded, measures
            )
            whole = pivot_cells(session, joins, clause, [], [], folded, measures)

        return Pivot(
            rows=[one.row for one in row_margin],
            columns=[one.column for one in column_margin],
            cells=cells,
            row_margin=row_margin,
            column_margin=column_margin,
            total=whole[0] if whole else PivotCell(measures=dict.fromkeys(measures)),
        )

    def explain(self, target: type, criteria: Criteria | None = None) -> "Explained":
        """What this criteria will do, without doing it.

            out     Explained(sql='SELECT … WHERE … ORDER BY …', ordering=['-posted_at', '-id'],
                              dropped=[Dropped(legacy_flag, unknown_field)],
                              relations=['author', 'author.books'], statements=4)

        For the three questions a criteria raises before it runs: what SQL it becomes, what of
        it the model refused, and how many calls it will cost. Nothing is executed.
        """
        criteria = criteria or Criteria()
        model, _ = model_and_collection(target)
        prepared = self.prepare(model, criteria)
        statement = self._statement_from(model, criteria, prepared)
        relations = _relations_named(model, criteria.specification)
        counted = criteria.count is not CountMode.NONE
        return Explained(
            sql=str(statement.compile(self.database.engine)),
            ordering=[
                ("-" if sort.descending else "") + sort.field for sort in prepared.order
            ],
            dropped=list(prepared.dropped),
            relations=relations,
            statements=1 + (1 if counted else 0) + len(relations),
        )
