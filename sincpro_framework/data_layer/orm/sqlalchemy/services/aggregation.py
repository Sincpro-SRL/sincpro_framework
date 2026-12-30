"""Grouping, folding and crossing rows in SQL: the statements behind `group_by_levels`, `measures`
and `pivot` — one per level or per axis, never one per bucket."""

import types
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Numeric, Select, String, and_, cast, distinct, func, or_, select
from sqlalchemy.orm import Session

from sincpro_framework.data_layer import exceptions
from sincpro_framework.data_layer.orm.sqlalchemy.services import sql_translator
from sincpro_framework.data_layer.orm.sqlalchemy.services.field_paths import (
    GroupingColumn,
    Joins,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.model_introspection import (
    ModelIntrospection,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.sql_translator import Readable
from sincpro_framework.ddd.criteria import (
    Aggregation,
    Bucket,
    Criteria,
    Grain,
    Grouping,
    GroupingLevel,
    Measure,
    MeasureFunction,
    PivotCell,
)
from sincpro_framework.ddd.criteria.domain.grouping import GROUP_COUNT
from sincpro_framework.ddd.entity.entity_collection import identity_name
from sincpro_framework.ddd.entity.entity_meta import FieldType, Meta, ambient_resolution

WITHOUT_PERCENTILES = frozenset({"sqlite"})
"""The dialects with no `percentile_cont`. Named here so the refusal happens before a
statement exists, and says which engine could not."""


type GroupPath = tuple[Any, ...]
"""The values that lead to a group, from the first level down to its own."""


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

    1. Each measure read as `Measure.read` writes it, its field checked on the model, and its
       function on what the field's type folds (`Grouping.check_measures`) — a `Money` folds
       nothing, so no sum ever adds two currencies.
    2. The column of each, then by function:
       2.1 `count_distinct` — `count(DISTINCT column)`;
       2.2 `percentile` and `median` — refused on a dialect without them, otherwise
           `percentile_cont(fraction) WITHIN GROUP (ORDER BY column)`, 0.5 for the median.
           PostgreSQL interpolates a decimal as a float, so it is asked back as a decimal: read
           as the column is, the median 49.995 of an amount would be 49.99;
       2.3 `bool_and` and `bool_or` — in the dialect's own words (`_boolean_fold`);
       2.4 anything else — `func.<function>(column)`.
    Final: the columns, each labelled with its measure's name, in the order given.
    """
    asked = {name: Measure.read(written) for name, written in measures.items()}
    Grouping(measures=asked).check_measures(
        {name: field.aggregates for name, field in meta.fields.items()}
    )
    columns = []
    for name, measure in asked.items():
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
            interpolated: Any = func.percentile_cont(fraction).within_group(column.asc())
            if dialect == "postgresql" and meta.field(measure.field).exact:
                interpolated = cast(interpolated, Numeric)
            columns.append(interpolated.label(name))
        elif measure.function in (MeasureFunction.BOOL_AND, MeasureFunction.BOOL_OR):
            columns.append(_boolean_fold(measure.function, column, dialect).label(name))
        else:
            columns.append(getattr(func, measure.function)(column).label(name))
    return columns


def one_of(column: Any, values: list[Any]) -> Any:
    """`column IN (values)`, with NULL spelled out: `IN` never matches it."""
    present = [value for value in values if value is not None]
    clause = column.in_(present)
    return or_(clause, column.is_(None)) if len(present) != len(values) else clause


def where_measures_clause(meta: Meta, grouping: Grouping, measures: dict[str, Any]) -> Any:
    """`having` as a clause over what the groups folded.

        in      Condition(count, GT, 10), measures {'debit': sum(debit), 'count': count(*)}
        out     count(*) > 10

    Context: the names it may read are `Grouping`'s rule, checked when the grouping was built;
    its values, the model's (`Meta.accept_measures`).
    """
    return sql_translator.clause_over(measures.__getitem__, meta.accept_measures(grouping))


def group_order(
    grouping: Grouping, columns: Sequence[GroupingColumn], measures: dict[str, Any]
) -> list[Any]:
    """How the groups of a level come back: by what the grouping's order names, then by each
    level's own value — the tiebreak that makes a page of groups the same page twice.

        levels [journal], measures {"debit": sum(debit), "count": count(*)}
        nothing asked                  ->  [journal_id ASC NULLS LAST]
        order count, descending        ->  [count(*) DESC, journal_id ASC NULLS LAST]
        order "debit", descending      ->  [sum(debit) DESC NULLS LAST, journal_id ASC NULLS LAST]
        order "-journal_id"            ->  [journal_id DESC NULLS FIRST]
        level customer, nothing asked  ->  [customer.name ASC NULLS LAST, customer_id ASC …]
        order "state", a deeper level  ->  [journal_id …]     that level orders its own groups

    Context: what an order may name is `Grouping`'s rule; a level not reached yet is skipped. How
    a level places its groups by their own value is `GroupingColumn.placed`. A measure with no
    number — a sum over rows that hold none — is placed as a row's NULL is (`order_over`): first
    ascending, last descending. Left unsaid, PostgreSQL would open «the greatest first» with it.
    """
    by_field = {column.level.field: column for column in columns}
    clauses, named = [], set()
    for sort in grouping.order:
        if sort.field in measures:
            measure = measures[sort.field]
            placed = measure.desc() if sort.descending else measure.asc()
            asked = grouping.measures.get(sort.field)
            if asked is not None and asked.over_no_rows() is None:
                placed = placed.nulls_last() if sort.descending else placed.nulls_first()
            clauses.append(placed)
        elif sort.field in by_field:
            clauses.extend(by_field[sort.field].placed(sort.descending))
        else:
            continue
        named.add(sort.field)
    return clauses + [
        clause
        for field, column in by_field.items()
        if field not in named
        for clause in column.placed(False)
    ]


def level_statement(
    joins: Joins,
    columns: Sequence[GroupingColumn],
    selected: list[Any],
    clause: Any,
    grouping: Grouping,
    measures: dict[str, Any],
) -> Select[Any]:
    """One level of groups: the rows `clause` selects grouped by the keys of `columns`, kept by
    what they measured (`where_measures`) and in the grouping's order. The tree, the count of
    groups and the page of groups are this statement, so the three never disagree on which
    groups exist.

        levels [owner], selected [count(*), sum(size)]
            ->  SELECT owner, count(*), sum(size) FROM … WHERE … GROUP BY owner
                HAVING … ORDER BY …, owner
        levels [customer], the same
            ->  SELECT customer_id, count(*), sum(size), customer.name FROM order
                LEFT OUTER JOIN customer … GROUP BY customer_id, customer.name …

    Context: `joins` adds what the levels' paths need to a statement over the model, limited
    to what the caller may read. The deepest level's display, when it names another record, is
    read last in the row; every level's display is grouped by, so the order may place groups by
    it.
    """
    shown = columns[-1].display
    displays = [column.display for column in columns if column.display is not None]
    keys = [column.key for column in columns]
    statement = joins.joined(
        select(*keys, *selected, *([shown] if shown is not None else [])).select_from(
            joins.model
        )
    )
    if clause is not None:
        statement = statement.where(clause)
    statement = statement.group_by(*keys, *displays)
    where_measures = where_measures_clause(
        ModelIntrospection.describe(joins.model), grouping, measures
    )
    if where_measures is not None:
        statement = statement.having(where_measures)
    return statement.order_by(*group_order(grouping, columns, measures))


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
    model: type, grouping: Grouping, dialect: str, readable: Readable
) -> tuple[Joins, GroupingColumn, dict[str, Any]]:
    """The first level's grouping column, read on the call's clock, the joins it needs, and what
    its groups measure."""
    joins = Joins(model, readable)
    column = GroupingColumn.of(
        joins, grouping.group_by[0], dialect, ambient_resolution().timezone
    )
    meta = ModelIntrospection.describe(model)
    return joins, column, measured(model, meta, grouping, dialect)


def refuse_texts_with_no_date(
    session: Session, joins: Joins, columns: Sequence[GroupingColumn], clause: Any
) -> None:
    """Refuses to cut a text to a unit of time when one of the rows holds no date in it.

        levels [customer, grain=month], a row with "acme"
            ->  InvalidCriteria: 'acme' is not a date: it cannot be cut to a unit of time
        levels [received, grain=month], every row a date written as ISO
            ->  None

    Context: whether a text holds dates is known only by reading it. Cut without asking, PostgreSQL
    fails and SQLite answers one group with no value for every row that holds none. One statement
    per level that cuts a text, and none otherwise: each text once, read as the memory store reads
    it (`Grain.of`).
    """
    for column in columns:
        field = ModelIntrospection.describe(column.path.end).field(column.path.field)
        if field.type is not FieldType.TEXT or not (column.level.grain or column.level.part):
            continue
        text = joins.column(column.path)
        written = joins.joined(select(text).select_from(joins.model))
        if clause is not None:
            written = written.where(clause)
        for one in session.scalars(written.where(text.is_not(None)).distinct()):
            Grain.DAY.of(one)


def groups_counted(
    session: Session,
    model: type,
    grouping: Grouping,
    clause: Any,
    dialect: str,
    readable: Readable,
) -> int:
    """How many groups the first level makes, in one statement and none of them built.

        SELECT count(*) FROM (SELECT owner FROM … GROUP BY owner HAVING …)

    Context: a level that fills also counts the values with no rows, which no `GROUP BY`
    answers; `Analyzes.count_groups` builds those instead of calling this.
    """
    joins, column, measures = first_level_columns(model, grouping, dialect, readable)
    refuse_texts_with_no_date(session, joins, [column], clause)
    groups = level_statement(joins, [column], [], clause, grouping, measures)
    return session.execute(
        select(func.count()).select_from(groups.order_by(None).subquery())
    ).scalar_one()


def first_level_page(
    session: Session,
    model: type,
    grouping: Grouping,
    clause: Any,
    dialect: str,
    readable: Readable,
) -> list[Any]:
    """The values of the first level's groups the grouping answers, on the page it asked for: what
    the rows read beside them are narrowed to (`one_of`)."""
    joins, column, measures = first_level_columns(model, grouping, dialect, readable)
    statement = level_statement(joins, [column], [], clause, grouping, measures)
    page = grouping.pagination
    if page is not None:
        statement = statement.limit(page.limit).offset(page.skipped())
    return [row[0] for row in session.execute(statement).all()]


def filtered_groups(
    joins: Joins,
    columns: Sequence[GroupingColumn],
    grouping: Grouping,
    clause: Any,
    dialect: str,
) -> list[tuple[Any, Select[Any]]]:
    """Per level, the group each row is in and the ones the filter over the groups leaves, each
    group named by the least identity of its rows.

        levels [state, customer], where_measures count > 1
            ->  [(min(id) OVER (PARTITION BY state),
                  SELECT min(id) FROM … GROUP BY state HAVING count(*) > 1),
                 (min(id) OVER (PARTITION BY state, customer),
                  SELECT min(id) FROM … GROUP BY state, customer HAVING count(*) > 1)]

    Context: a row is of a group that is answered when every level says so. An identity names the
    empty group as any other, which its value, `NULL`, does not: `IN` never matches it. A first
    level with a page is left out: the ones on it were filtered already (`first_level_page`).
    """
    model = joins.model
    measures = measured(model, ModelIntrospection.describe(model), grouping, dialect)
    identity = sql_translator.column_attribute(model, identity_name(model))
    named = func.min(cast(identity, String))
    filtered = []
    first = 1 if grouping.pagination is None else 2
    for depth in range(first, len(columns) + 1):
        above = columns[:depth]
        groups = level_statement(joins, above, [], clause, grouping, measures)
        filtered.append(
            (
                named.over(partition_by=[column.key for column in above]),
                groups.with_only_columns(named).order_by(None),
            )
        )
    return filtered


def ids_per_group(
    session: Session,
    model: type,
    meta: Meta,
    criteria: Criteria,
    clause: Any,
    columns: list[Any],
    joins: Joins,
) -> dict[GroupPath, tuple[list[Any], str | None]]:
    """The first page of identities of every group of the deepest level, in one statement.

        SELECT id, <sort columns>, <group columns> FROM (
          SELECT …, row_number() OVER (PARTITION BY <group columns> ORDER BY <order>) AS position,
                    count(*)     OVER (PARTITION BY <group columns>)                 AS total
          FROM model <joins> WHERE <clause>
        ) WHERE position <= :limit

    `joins` adds what the group columns read to the statement over the model. Ids and not
    rows: the page is a reference the consumer opens with `browse` when it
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
    # By its field's name: a value read through a subquery or a function has none of its own.
    sort_columns = [
        sql_translator.column_attribute(model, sort.field).label(sort.field) for sort in sorts
    ]
    position = (
        func.row_number()
        .over(partition_by=columns, order_by=order)
        .label(sql_translator.POSITION)
    )
    total = func.count().over(partition_by=columns).label(sql_translator.TOTAL)
    inner = joins.joined(select(*sort_columns, *keys, position, total).select_from(model))
    if clause is not None:
        inner = inner.where(clause)
    ranked = inner.subquery()
    statement = (
        select(ranked)
        .where(ranked.c[sql_translator.POSITION] <= criteria.limit)
        .order_by(*(ranked.c[key.name] for key in keys), ranked.c[sql_translator.POSITION])
    )

    pages: dict[tuple[Any, ...], tuple[list[Any], str | None]] = {}
    last: dict[tuple[Any, ...], tuple[Any, int]] = {}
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
    columns: Sequence[GroupingColumn],
    grouping: Grouping,
    meta: Meta,
    criteria: Criteria,
) -> list[Sequence[Any]]:
    """The rows of every level with the groups that have no rows added, as groups of 0.

        in      status filled, rows for 'open' and 'paid' only, choices open|paid|overdue
        out     the same rows plus ('overdue', 0, None…)

    Each level is completed under every parent it has, parents first, and put in the grouping's
    order again (`Aggregation.in_order`): the groups added never went through the database's.

    1. The criteria's filter as the model accepts it, and the empty value of each measure.
    2. Each level, top first:
       2.1 one that does not `fill` is left as it came;
       2.2 otherwise the values its axis can take — the choices of the field its path reaches,
           true and false for a boolean — narrowed by the filter, a date range read on the
           level's clock;
       2.3 its parents: none for the first level, else every distinct path of the level
           above as completed;
       2.4 under each parent, each value with no row added as `(*parent, value, 0, *empties)`;
       2.5 the level in order again — what nests under each parent follows it.
    Final: every level's rows, filled.
    """
    where, _ = meta.accept(criteria.expression)
    empties = [measure.over_no_rows() for measure in grouping.measures.values()]
    numbers = [GROUP_COUNT, *grouping.measures]
    completed: list[Sequence[Any]] = []
    for how_deep, rows in enumerate(rows_by_level, start=1):
        column = columns[how_deep - 1]
        level = column.level
        if not level.fill:
            completed.append(rows)
            continue
        field = ModelIntrospection.describe(column.path.end).field(column.path.field)
        values = Aggregation.axis_values(
            level, field.choices, field.type is FieldType.BOOLEAN, where, column.timezone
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
        completed.append(
            Aggregation.in_order(
                [*rows, *added],
                grouping,
                level,
                lambda row, at=how_deep: (row[at - 1], dict(zip(numbers, row[at:]))),
                field.choices,
            )
        )
    return completed


def _rows_of_levels(
    session: Session,
    joins: Joins,
    columns: list[GroupingColumn],
    clause: Any,
    grouping: Grouping,
    measures: dict[str, Any],
) -> tuple[list[Sequence[Any]], dict[GroupPath, Any], Any]:
    """The rows of every level, one statement each: the values down to it, its count and its
    measures — and, beside them, the display of each group that names another record, and the
    clause narrowed to the groups on the page.

    Context: everything after the first level — the levels below, the ids of each group —
    answers for the groups on its page and for nothing else: a page of groups that dragged the
    whole tree behind it would cost what the page was asked to save. A group its
    `where_measures` leaves out takes the groups under it along, which may answer it themselves.
    """
    # Count first, then each measure: the layout a row is read by, and `filled_levels` writes.
    answered = [measures[GROUP_COUNT], *(measures[name] for name in grouping.measures)]
    rows_by_level: list[Sequence[Any]] = []
    displays: dict[GroupPath, Any] = {}
    within_page = clause
    for how_deep, column in enumerate(columns, start=1):
        statement = level_statement(
            joins, columns[:how_deep], answered, within_page, grouping, measures
        )
        page = grouping.pagination if how_deep == 1 else None
        if page is not None:
            statement = statement.limit(page.limit).offset(page.skipped())
        rows: Sequence[Any] = session.execute(statement).all()
        if column.display is not None:
            displays.update((tuple(row[:how_deep]), row[-1]) for row in rows)
            rows = [tuple(row[:-1]) for row in rows]
        if rows_by_level and grouping.where_measures is not None:
            parents = {tuple(row[: how_deep - 1]) for row in rows_by_level[-1]}
            rows = [row for row in rows if tuple(row[: how_deep - 1]) in parents]
        rows_by_level.append(rows)
        if page is not None:
            on_the_page = one_of(column.key, [row[0] for row in rows])
            within_page = on_the_page if clause is None else and_(clause, on_the_page)
    return rows_by_level, displays, within_page


def _openings(
    columns: list[GroupingColumn], rows_by_level: list[Sequence[Any]], criteria: Criteria
) -> dict[GroupPath, Criteria]:
    """The criteria that opens each group: its parent's AND its own value — a range when the
    level cuts a date, a crossing when its path crosses relations.

    Context: opening a group is a plain reading of its rows, so the grouping stays behind: a
    page asked on the bucket's criteria would be read as «a page per group». A part of a date
    cannot be opened — `Bucket.openable` says so — and carries its parent's criteria instead of
    a filter that would select rows that are not its own.
    """
    opens: dict[GroupPath, Criteria] = {(): criteria}
    for how_deep, rows in enumerate(rows_by_level, start=1):
        column = columns[how_deep - 1]
        for row in rows:
            path = tuple(row[:how_deep])
            opened = opens[path[:-1]]
            if column.level.opens:
                opened = opened.merged_with(Criteria(selection=column.opening(path[-1])))
            opens[path] = opened.model_copy(update={"grouping": Grouping()})
    return opens


def _nested(
    grouping: Grouping,
    rows_by_level: list[Sequence[Any]],
    opens: dict[GroupPath, Criteria],
    displays: dict[GroupPath, Any],
    pages: dict[GroupPath, tuple[list[Any], str | None]],
) -> list[Bucket]:
    """The groups of the first level, each with those under it: built bottom-up, so a bucket is
    built once with its children in hand."""
    children: dict[GroupPath, list[Bucket]] = {}
    for how_deep in range(len(rows_by_level), 0, -1):
        level = grouping.group_by[how_deep - 1]
        for row in rows_by_level[how_deep - 1]:
            path = tuple(row[:how_deep])
            ids, next_cursor = pages.get(path, ([], None))
            # A translated display is read in the call's language by its `str`.
            shown = displays.get(path)
            children.setdefault(path[:-1], []).append(
                Bucket(
                    field=level.field,
                    value=path[-1],
                    display=None if shown is None else str(shown),
                    count=row[how_deep],
                    measures=dict(zip(grouping.measures, row[how_deep + 1 :])),
                    criteria=opens[path],
                    ids=ids,
                    cursor=next_cursor,
                    groups=children.get(path, []),
                    openable=level.opens,
                )
            )
    return children.get((), [])


def bucketed(
    session: Session,
    model: type,
    criteria: Criteria,
    grouping: Grouping,
    clause: Any,
    dialect: str,
    readable: Readable,
) -> list[Bucket]:
    """Every level the grouping names, one statement per level and never one per bucket.

        in      Dataset, Criteria(), by (produced_by, registered_at:month)
        level 1 SELECT produced_by, count(*), sum(row_count) GROUP BY produced_by
        level 2 SELECT produced_by, month, count(*), sum(…) GROUP BY produced_by, month
        out     [Bucket(produced_by, None, 187, {'rows': …}, criteria=…, groups=[…])]

    1. Every level's path resolved once, its column joined in and cut on the call's clock
       (`GroupingColumn`); one `Joins` for all of them, so the levels share their joins. A text
       cut to a unit of time holds dates, or is refused (`refuse_texts_with_no_date`).
    2. Per level, every bucket of it counted and folded exactly in one statement, ordered so
       children arrive under parents (`_rows_of_levels`); the gaps a level asks for, filled.
    3. The criteria that opens each bucket (`_openings`), and the ids of its rows when the
       criteria asks for a page — one of no rows is «the groups, not the rows».
    Final: each bucket with its children (`_nested`).

    Two levels over eight buckets is two statements, not nine; four levels over a ledger
    is four. The size of the answer is the number of groups, which `by` decides.
    """
    meta = ModelIntrospection.describe(model)
    grouping.check_levels(criteria.pagination)
    timezone = ambient_resolution().timezone
    joins = Joins(model, readable)
    columns = [
        GroupingColumn.of(joins, level, dialect, timezone) for level in grouping.group_by
    ]
    refuse_texts_with_no_date(session, joins, columns, clause)
    measures = measured(model, meta, grouping, dialect)
    rows_by_level, displays, within_page = _rows_of_levels(
        session, joins, columns, clause, grouping, measures
    )
    if any(level.fill for level in grouping.group_by):
        rows_by_level = filled_levels(rows_by_level, columns, grouping, meta, criteria)
    pages: dict[GroupPath, tuple[list[Any], str | None]] = {}
    if criteria.pagination.asked and criteria.limit:
        keys = [column.key for column in columns]
        pages = ids_per_group(session, model, meta, criteria, within_page, keys, joins)
    opens = _openings(columns, rows_by_level, criteria)
    return _nested(grouping, rows_by_level, opens, displays, pages)


def pivot_cells(
    session: Session,
    joins: Joins,
    clause: Any,
    row_columns: list[GroupingColumn],
    column_columns: list[GroupingColumn],
    folded: list[Any],
    measures: dict[str, str],
) -> list[PivotCell]:
    """One `GROUP BY` over whichever axes were handed in; no axis at all is the total.

        rows [journal_id], columns [month], measures {"debit": "sum(debit)"}
            ->  [PivotCell(row=[1], column=["2026-08"], count=4, measures={"debit": 400}),
                 PivotCell(row=[1], column=["2026-09"], count=2, measures={"debit": 150}), …]
        no rows, no columns
            ->  [PivotCell(row=[], column=[], count=6, measures={"debit": 550})]

    The cells come ordered by the row axes, then the column axes, each by its value as groups are
    — a choice where it is declared —, an axis with no value last. `joins` adds what the axes'
    paths need to the statement over the model.
    """
    columns = [*row_columns, *column_columns]
    keys = [column.key for column in columns]
    statement = joins.joined(select(*keys, func.count(), *folded).select_from(joins.model))
    if clause is not None:
        statement = statement.where(clause)
    if keys:
        statement = statement.group_by(*keys).order_by(
            *(one.asc().nulls_last() for column in columns for one in column.by_value)
        )
    return [
        PivotCell(
            row=list(row[: len(row_columns)]),
            column=list(row[len(row_columns) : len(keys)]),
            count=row[len(keys)],
            measures=dict(zip(measures, row[len(keys) + 1 :])),
        )
        for row in session.execute(statement).all()
    ]
