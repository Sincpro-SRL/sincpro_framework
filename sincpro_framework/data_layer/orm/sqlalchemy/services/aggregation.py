"""Grouping, folding and crossing rows in SQL: the statements behind `group_by_levels`, `measures`
and `pivot` — one per level or per axis, never one per bucket."""

import types
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Select, and_, distinct, func, or_, select
from sqlalchemy.orm import Session

from sincpro_framework.data_layer import exceptions
from sincpro_framework.data_layer.orm.sqlalchemy.services import sql_translator
from sincpro_framework.data_layer.orm.sqlalchemy.services.model_introspection import (
    ModelIntrospection,
)
from sincpro_framework.ddd.criteria import (
    Aggregation,
    Bucket,
    Criteria,
    Grouping,
    GroupingLevel,
    Measure,
    MeasureFunction,
    PivotCell,
    Resolution,
)
from sincpro_framework.ddd.criteria.domain.grouping import GROUP_COUNT
from sincpro_framework.ddd.entity.entity_meta import FieldType, Meta, ambient_resolution

WITHOUT_PERCENTILES = frozenset({"sqlite"})
"""The dialects with no `percentile_cont`. Named here so the refusal happens before a
statement exists, and says which engine could not."""


def level_of(one: str | GroupingLevel) -> GroupingLevel:
    """A level as a caller writes it.

    in  "posted_at:month"  →  out  GroupingLevel(field='posted_at', grain='month')
    in  "journal_id"       →  out  GroupingLevel(field='journal_id')
    """
    if isinstance(one, GroupingLevel):
        return one
    field, _, grain = one.partition(":")
    return GroupingLevel.read({"field": field, "grain": grain or None})


NATIVE_BOOLEAN_FOLDS = frozenset({"postgresql", "duckdb"})
"""The dialects with `bool_and` and `bool_or`. The rest hold a boolean as 0 and 1, where «all of
them» is a minimum of 1 and «any of them» a maximum of 1."""


def _boolean_fold(function: MeasureFunction, column: Any, dialect: str) -> Any:
    """`bool_and` / `bool_or` over a boolean column, in the dialect's own words.

    in      bool_and, Invoice.paid, "postgresql"   →  out  bool_and(invoice.paid)
    in      bool_and, Invoice.paid, "sqlite"       →  out  min(invoice.paid) = 1
    """
    if dialect in NATIVE_BOOLEAN_FOLDS:
        return getattr(func, function)(column)
    return (
        func.min(column) if function is MeasureFunction.BOOL_AND else func.max(column)
    ) == 1


def measure_columns(
    model: type, meta: Meta, measures: dict[str, Any], dialect: str = ""
) -> list[Any]:
    """`{'debit': ('sum', 'debit')}` as labelled aggregate columns, each name checked first.

    What a measure IS — which functions exist, how one is written — is `Measure.read` and
    nowhere else, so there is one answer for a criteria, for a pivot and for this.

    Two of them do not compile to `func.<name>(column)`:

    - `count_distinct` is `count(DISTINCT column)`, which every engine has;
    - `percentile` is `percentile_cont(f) WITHIN GROUP (ORDER BY column)`, which **SQLite does
      not have**. It is refused here, by name, rather than reaching the database and coming
      back as "no such function": a caller reading that message would look for the bug in the
      wrong place.

        measure_columns(Invoice, meta, {"total": ("sum", "total"),
                                        "clients": ("count_distinct", "client_id")}, "sqlite")
            ->  [sum(invoice.total) AS total, count(DISTINCT invoice.client_id) AS clients]
        measure_columns(Invoice, meta, {"mid": ("median", "total")}, "sqlite")
            ->  InvalidCriteria("'sqlite' does not compute percentiles; …")

    1. Each measure read as `Measure.read` writes it, and its field checked on the model.
    2. Its column, then by function:
       2.1 `count_distinct` — `count(DISTINCT column)`;
       2.2 `percentile` and `median` — refused on a dialect without them, otherwise
           `percentile_cont(fraction) WITHIN GROUP (ORDER BY column)`, 0.5 for the median;
       2.3 `bool_and` and `bool_or` — refused over a field that is not boolean, otherwise in
           the dialect's own words (`_boolean_fold`);
       2.4 anything else — `func.<function>(column)`.
    Final: the columns, each labelled with its measure's name, in the order given.
    """
    columns = []
    for name, written in measures.items():
        measure = Measure.read(written)
        meta.field(measure.field)
        column = sql_translator.column_attribute(model, measure.field)

        if measure.function is MeasureFunction.COUNT_DISTINCT:
            columns.append(func.count(distinct(column)).label(name))
        elif measure.function in (MeasureFunction.PERCENTILE, MeasureFunction.MEDIAN):
            if dialect in WITHOUT_PERCENTILES:
                raise exceptions.InvalidCriteria(
                    f"'{dialect}' does not compute percentiles; ask for one over a database "
                    "that does, or answer it in memory"
                )
            fraction = 0.5 if measure.function is MeasureFunction.MEDIAN else measure.argument
            columns.append(
                func.percentile_cont(fraction).within_group(column.asc()).label(name)
            )
        elif measure.function in (MeasureFunction.BOOL_AND, MeasureFunction.BOOL_OR):
            Grouping(measures={name: measure}).check_measures(
                {measure.field: meta.field(measure.field).type.value}
            )
            columns.append(_boolean_fold(measure.function, column, dialect).label(name))
        else:
            columns.append(getattr(func, measure.function)(column).label(name))
    return columns


def one_of(column: Any, values: list[Any]) -> Any:
    """`column IN (values)`, with NULL spelled out: `IN` never matches it."""
    present = [value for value in values if value is not None]
    clause = column.in_(present)
    return or_(clause, column.is_(None)) if len(present) != len(values) else clause


def where_measures_clause(grouping: Grouping, measures: dict[str, Any]) -> Any:
    """`having` as a clause over what the groups folded.

        in      Condition(count, GT, 10), measures {'debit': sum(debit), 'count': count(*)}
        out     count(*) > 10

    Context: the names it may read are `Grouping`'s rule, checked when the grouping was built.
    """
    having = grouping.where_measures
    if having is None:
        return None
    if Resolution.has_dynamic_values(having):
        having = Resolution.resolve(having, ambient_resolution())
    return sql_translator.clause_over(measures.__getitem__, having)


def group_order(grouping: Grouping, keys: list[Any], measures: dict[str, Any]) -> list[Any]:
    """How the groups of a level come back: by what the grouping's order names, then by the
    level's own columns — the tiebreak that makes a page of groups the same page twice.

        keys [journal_id], measures {"debit": sum(debit), "count": count(*)}
        nothing asked                  ->  [journal_id]
        order count, descending        ->  [count(*) DESC, journal_id]
        order "debit", descending      ->  [sum(debit) DESC, journal_id]
        order "-journal_id"            ->  [journal_id DESC]
        order "state", a deeper level  ->  [journal_id]       that level orders its own groups

    Context: what an order may name is `Grouping`'s rule; a level not reached yet is skipped.
    """
    by_field = {level.field: column for level, column in zip(grouping.group_by, keys)}
    clauses, named = [], set()
    for sort in grouping.order:
        # `or` would ask a column for its truth, which SQLAlchemy refuses on purpose.
        column = measures[sort.field] if sort.field in measures else by_field.get(sort.field)
        if column is not None:
            clauses.append(column.desc() if sort.descending else column.asc())
            named.add(sort.field)
    return clauses + [column for field, column in by_field.items() if field not in named]


def level_statement(
    model: type,
    keys: list[Any],
    selected: list[Any],
    clause: Any,
    grouping: Grouping,
    measures: dict[str, Any],
) -> Select:
    """One level of groups: the rows `clause` selects grouped by `keys`, kept by what they
    measured (`where_measures`) and in the grouping's order. The tree, the count of groups and
    the page of groups are this statement, so the three never disagree on which groups exist.

        keys [owner], selected [count(*), sum(size)]
            ->  SELECT owner, count(*), sum(size) FROM … WHERE … GROUP BY owner
                HAVING … ORDER BY …, owner
    """
    statement = select(*keys, *selected).select_from(model)
    if clause is not None:
        statement = statement.where(clause)
    statement = statement.group_by(*keys)
    where_measures = where_measures_clause(grouping, measures)
    if where_measures is not None:
        statement = statement.having(where_measures)
    return statement.order_by(*group_order(grouping, keys, measures))


def measured(model: type, meta: Meta, grouping: Grouping, dialect: str) -> dict[str, Any]:
    """What every group answers, by the name `where_measures` and `order` read it.

        measures {"weight": sum size}   ->  {"weight": sum(size) AS weight, "count": count(*)}

    Context: the same `measure_columns` the standalone folds and the pivot use, so a percentile
    is refused here too instead of reaching the database as `percentile(size)`.
    """
    folded = measure_columns(model, meta, dict(grouping.measures), dialect)
    return dict(zip(grouping.measures, folded)) | {
        GROUP_COUNT: func.count().label(GROUP_COUNT)
    }


def first_level_columns(
    model: type, grouping: Grouping, dialect: str
) -> tuple[Any, dict[str, Any]]:
    """The first level's grouping column, its field checked, and what its groups measure."""
    meta = ModelIntrospection.describe(model)
    level = grouping.group_by[0]
    meta.field(level.field)
    column = sql_translator.grouping_column(model, level, dialect)
    return column, measured(model, meta, grouping, dialect)


def groups_counted(
    session: Session, model: type, grouping: Grouping, clause: Any, dialect: str
) -> int:
    """How many groups the first level makes, in one statement and none of them built.

        SELECT count(*) FROM (SELECT owner FROM … GROUP BY owner HAVING …)

    Context: a level that fills also counts the values with no rows, which no `GROUP BY`
    answers; `Analyzes.count_groups` builds those instead of calling this.
    """
    column, measures = first_level_columns(model, grouping, dialect)
    groups = level_statement(model, [column], [], clause, grouping, measures).order_by(None)
    return session.execute(select(func.count()).select_from(groups.subquery())).scalar_one()


def first_level_page(
    session: Session, model: type, grouping: Grouping, clause: Any, dialect: str
) -> list[Any]:
    """The values of the first level's groups on the page the grouping asked for — what the
    rows read beside a page of groups are narrowed to (`one_of`)."""
    column, measures = first_level_columns(model, grouping, dialect)
    statement = level_statement(model, [column], [], clause, grouping, measures)
    page = grouping.pagination
    if page is not None:
        statement = statement.limit(page.limit).offset(page.skipped())
    return [row[0] for row in session.execute(statement).all()]


def ids_per_group(
    session: Session,
    model: type,
    meta: Meta,
    criteria: Criteria,
    clause: Any,
    columns: list[Any],
) -> dict[tuple, tuple[list[Any], str | None]]:
    """The first page of identities of every group of the deepest level, in one statement.

        SELECT id, <sort columns>, <group columns> FROM (
          SELECT …, row_number() OVER (PARTITION BY <group columns> ORDER BY <order>) AS position,
                    count(*)     OVER (PARTITION BY <group columns>)                 AS total
          FROM model WHERE <clause>
        ) WHERE position <= :limit

    Ids and not rows: the page is a reference the consumer opens with `browse` when it
    wants, and the specification never runs for rows nobody will look at. The cursor per
    group is minted from the sort values of its last id, so going on inside the group is an
    ordinary `search` with `bucket.criteria.resuming_from(bucket.cursor)`.

    1. The criteria's order, as sorts and as clauses; the group columns labelled.
    2. The inner select: the sort columns, the group columns, each row's position in its
       group under that order, and its group's total — over the rows `clause` selects.
    3. The outer select takes the first `criteria.limit` rows of each group, ordered by group
       then position.
    4. Each row read: its ids appended under its group's path; the group's last row remembered.
    Final: per group, its ids and a cursor minted from its last row — `None` when the page
    already holds every row of the group.
    """
    sorts = meta.ordering(criteria.order)
    order = sql_translator.order_clauses(model, sorts)
    keys = [
        column.label(f"{sql_translator.GROUP_KEY}{index}")
        for index, column in enumerate(columns)
    ]
    sort_columns = [sql_translator.column_attribute(model, sort.field) for sort in sorts]
    position = (
        func.row_number()
        .over(partition_by=columns, order_by=order)
        .label(sql_translator.POSITION)
    )
    total = func.count().over(partition_by=columns).label(sql_translator.TOTAL)
    inner = select(*sort_columns, *keys, position, total).select_from(model)
    if clause is not None:
        inner = inner.where(clause)
    sub = inner.subquery()
    statement = (
        select(sub)
        .where(sub.c[sql_translator.POSITION] <= criteria.limit)
        .order_by(*(sub.c[key.name] for key in keys), sub.c[sql_translator.POSITION])
    )

    pages: dict[tuple, tuple[list[Any], str | None]] = {}
    last: dict[tuple, tuple[Any, int]] = {}
    for row in session.execute(statement).all():
        path = tuple(row[len(sorts) + index] for index in range(len(keys)))
        ids, _ = pages.setdefault(path, ([], None))
        ids.append(getattr(row, meta.identity))
        last[path] = (row, row[-1])
    for path, (row, total_rows) in last.items():
        ids, _ = pages[path]
        position = types.SimpleNamespace(
            **{sort.field: getattr(row, sort.field) for sort in sorts}
        )
        cursor = (
            criteria.pagination.next_from(position, sorts) if total_rows > len(ids) else None
        )
        pages[path] = (ids, cursor)
    return pages


def filled_levels(
    rows_by_level: list[Sequence[Any]],
    levels: Sequence[GroupingLevel],
    grouping: Grouping,
    meta: Meta,
    criteria: Criteria,
) -> list[Sequence[Any]]:
    """The rows of every level with the groups that have no rows added, as groups of 0.

        in      status filled, rows for 'open' and 'paid' only, choices open|paid|overdue
        out     the same rows plus ('overdue', 0, None…)

    Each level is completed under every parent it has, parents first, and ordered again by the
    level's own values unless the grouping chose another order: a filled group has no number to
    be placed by, so under a chosen order it follows the groups that have rows.

    1. The criteria's filter as the model accepts it, and the empty value of each measure.
    2. Each level, top first:
       2.1 one that does not `fill` is left as it came;
       2.2 otherwise the values its axis can take — the field's choices, true and false for
           a boolean — narrowed by the filter;
       2.3 its parents: none for the first level, else every distinct path of the level
           above as completed;
       2.4 under each parent, each value with no row added as `(*parent, value, 0, *empties)`;
       2.5 without a chosen order, sorted by the path — `None` last, and by text when the
           values cannot be compared.
    Final: every level's rows, filled.
    """
    where, _ = meta.accept(criteria.expression)
    empties = [measure.over_no_rows() for measure in grouping.measures.values()]
    completed: list[Sequence[Any]] = []
    for how_deep, rows in enumerate(rows_by_level, start=1):
        level = levels[how_deep - 1]
        if not level.fill:
            completed.append(rows)
            continue
        field = meta.field(level.field)
        values = Aggregation.axis_values(
            level, field.choices, field.type is FieldType.BOOLEAN, where
        )
        parents = (
            [()]
            if how_deep == 1
            else sorted({tuple(row[: how_deep - 1]) for row in completed[-1]}, key=str)
        )
        present = {tuple(row[:how_deep]) for row in rows}
        added = [
            (*parent, value, 0, *empties)
            for parent in parents
            for value in values
            if (*parent, value) not in present
        ]
        everything = [*rows, *added]
        if not grouping.order:
            try:
                everything.sort(
                    key=lambda row: tuple((one is None, one) for one in row[:how_deep])
                )
            except TypeError:
                everything.sort(
                    key=lambda row: tuple((one is None, str(one)) for one in row[:how_deep])
                )
        completed.append(everything)
    return completed


def bucketed(
    session: Session,
    model: type,
    criteria: Criteria,
    grouping: Grouping,
    clause: Any,
    dialect: str,
) -> list[Bucket]:
    """Every level the grouping names, one statement per level and never one per bucket.

        in      Dataset, Criteria(), by (produced_by, registered_at:month)
        level 1 SELECT produced_by, count(*), sum(row_count) GROUP BY produced_by
        level 2 SELECT produced_by, month, count(*), sum(…) GROUP BY produced_by, month
        out     [Bucket(produced_by, None, 187, {'filas': …}, criteria=…, groups=[…])]

    1. Validate every level's field once; build its grouping column for this dialect.
    2. Per level, group by the columns down to it: every bucket of that level, counted
       and folded exactly, in one statement, ordered so children arrive under parents.
    3. Per bucket, the criteria that opens it: the parent's AND this value, as a range
       when the level cuts a date, because the bucket's value is text and not a date.
    4. Final: nest bottom-up, so a bucket is built once with its children in hand.

    Two levels over eight buckets is two statements, not nine; four levels over a ledger
    is four. The size of the answer is the number of groups, which `by` decides.
    """
    meta = ModelIntrospection.describe(model)
    resolved = grouping.group_by
    grouping.check_levels(criteria.pagination)
    columns = []
    for level in resolved:
        meta.field(level.field)
        columns.append(sql_translator.grouping_column(model, level, dialect))
    measures = measured(model, meta, grouping, dialect)
    # Count first, then each measure: the layout a row is read by, and `filled_levels` writes.
    answered = [measures[GROUP_COUNT], *(measures[name] for name in grouping.measures)]

    rows_by_level: list[Sequence[Any]] = []
    # Everything after the first level — the levels below, the ids of each group — answers for
    # the groups on its page and for nothing else: a page of groups that dragged the whole tree
    # behind it would cost what the page was asked to save.
    within_page = clause
    for how_deep in range(1, len(resolved) + 1):
        statement = level_statement(
            model, columns[:how_deep], answered, within_page, grouping, measures
        )
        page = grouping.pagination if how_deep == 1 else None
        if page is not None:
            statement = statement.limit(page.limit).offset(page.skipped())
        rows = session.execute(statement).all()
        rows_by_level.append(rows)
        if page is not None:
            on_the_page = one_of(columns[0], [row[0] for row in rows])
            within_page = on_the_page if clause is None else and_(clause, on_the_page)

    if any(level.fill for level in resolved):
        rows_by_level = filled_levels(rows_by_level, resolved, grouping, meta, criteria)

    opens: dict[tuple, Criteria] = {(): criteria}
    for how_deep, rows in enumerate(rows_by_level, start=1):
        level = resolved[how_deep - 1]
        for row in rows:
            path = tuple(row[:how_deep])
            # Opening a group is a plain reading of its rows: the grouping stays behind, or
            # a page asked on the bucket's criteria would be read as «a page per group». A
            # part of a date cannot be opened — `Bucket.openable` says so — and carries the
            # parent's criteria instead of a filter that would select rows that are not its own.
            opens[path] = (
                opens[path[:-1]]
                if not level.opens
                else opens[path[:-1]].merged_with(
                    Criteria(selection=sql_translator.bucket_condition(level, path[-1]))
                )
            ).model_copy(update={"grouping": Grouping()})

    # A page of no rows is «the groups, not the rows»: no group has ids to read.
    pages = (
        ids_per_group(session, model, meta, criteria, within_page, columns)
        if criteria.pagination.asked and criteria.limit
        else {}
    )

    children: dict[tuple, list[Bucket]] = {}
    for how_deep in range(len(resolved), 0, -1):
        level = resolved[how_deep - 1]
        for row in rows_by_level[how_deep - 1]:
            path, count, measures = (
                tuple(row[:how_deep]),
                row[how_deep],
                row[how_deep + 1 :],
            )
            ids, next_cursor = pages.get(path, ([], None))
            children.setdefault(path[:-1], []).append(
                Bucket(
                    field=level.field,
                    value=path[-1],
                    count=count,
                    measures=dict(zip(grouping.measures, measures)),
                    criteria=opens[path],
                    ids=ids,
                    cursor=next_cursor,
                    groups=children.get(path, []),
                    openable=level.opens,
                )
            )
    return children.get((), [])


def pivot_cells(
    session: Session,
    model: type,
    clause: Any,
    row_columns: list[Any],
    column_columns: list[Any],
    folded: list[Any],
    measures: dict[str, str],
) -> list[PivotCell]:
    """One `GROUP BY` over whichever axes were handed in; no axis at all is the total.

        rows [journal_id], columns [month], measures {"debit": "sum(debit)"}
            ->  [PivotCell(row=[1], column=["2026-08"], count=4, measures={"debit": 400}),
                 PivotCell(row=[1], column=["2026-09"], count=2, measures={"debit": 150}), …]
        no rows, no columns
            ->  [PivotCell(row=[], column=[], count=6, measures={"debit": 550})]

    The cells come ordered by the row axes, then the column axes.
    """
    keys = [*row_columns, *column_columns]
    statement = select(*keys, func.count(), *folded).select_from(model)
    if clause is not None:
        statement = statement.where(clause)
    if keys:
        statement = statement.group_by(*keys).order_by(*keys)
    return [
        PivotCell(
            row=list(row[: len(row_columns)]),
            column=list(row[len(row_columns) : len(keys)]),
            count=row[len(keys)],
            measures=dict(zip(measures, row[len(keys) + 1 :])),
        )
        for row in session.execute(statement).all()
    ]
