"""How records held in memory are ordered, grouped and measured — as a database does it: NULL placed
where `NULLS FIRST` and `NULLS LAST` place it, left out of every measure, and a measure over no
value answered as SQL answers it.

    in_order(invoices, (Sort(field="total", descending=True),))    ->  the greatest first
    past_cursor(invoices, keys, sorts)                             ->  the rows after the cursor's
    measured(invoices, {"total": Measure(sum, total)})             ->  {"total": Decimal("1250.00")}
    bucket_tree(invoices, grouping, criteria, levels, meta, …)     ->  [Bucket(value="open", …), …]

`MemoryRepository` filters and hands the rows over: nothing here knows where they are held. The
same questions over a database are SQL (`orm/sqlalchemy/services/aggregation.py`), and the tests
hold both to the same answers.
"""

from collections.abc import Callable, Mapping
from datetime import tzinfo
from decimal import Decimal
from typing import Any

from sincpro_framework.ddd.by_tenant import ByTenant
from sincpro_framework.ddd.criteria import (
    Aggregation,
    Bucket,
    Criteria,
    CursorKeys,
    Evaluation,
    Grouping,
    GroupingLevel,
    Measure,
    MeasureFunction,
    Sort,
)
from sincpro_framework.ddd.criteria.domain.grouping import GROUP_COUNT
from sincpro_framework.ddd.entity.entity_meta import FieldType, Meta


def _percentile(values: list[Any], fraction: float) -> Any:
    """The value at a fraction of the sorted values, at least one, interpolating between the two
    it falls between — the same `percentile_cont` a database computes, so a Feature tested here
    and run against Postgres reads the same number.

    >>> _percentile([1, 2, 3, 4], 0.5)
    2.5
    """
    ordered = sorted(values)
    at = fraction * (len(ordered) - 1)
    below, above = int(at), min(int(at) + 1, len(ordered) - 1)
    if below == above:
        return ordered[below]
    # A decimal column is interpolated as a decimal, because a decimal times a float is an error.
    reach = Decimal(str(at - below)) if isinstance(ordered[below], Decimal) else at - below
    return ordered[below] + (ordered[above] - ordered[below]) * reach


MEASURES: Mapping[MeasureFunction, Callable[[list[Any]], Any]] = {
    MeasureFunction.COUNT: len,
    MeasureFunction.COUNT_DISTINCT: lambda values: len(set(values)),
    MeasureFunction.SUM: sum,
    MeasureFunction.MIN: min,
    MeasureFunction.MAX: max,
    MeasureFunction.AVG: lambda values: sum(values) / len(values),
    MeasureFunction.MEDIAN: lambda values: _percentile(values, 0.5),
    MeasureFunction.BOOL_AND: all,
    MeasureFunction.BOOL_OR: any,
}
"""Each function over the values a group holds, at least one. `percentile` is not here: it is the
only one that takes an argument of its own."""


def field_value(record: Any, field: str) -> Any:
    """A record's field as a statement reads it — a value per tenant as the tenant in play's,
    what SQL compares, orders, groups and answers. A field its class does not have, an extension's
    on a record that is not one, is no value: its column is NULL."""
    found = getattr(record, field, None)
    return found.current if isinstance(found, ByTenant) else found


def measured(records: list[Any], measures: Mapping[str, Measure]) -> dict[str, Any]:
    """Each measure over `records`, by the name it was asked with.

        measured(invoices, {"total": Measure(sum, total)})   amounts 10, None, 30   ->  {"total": 40}
        measured(invoices, {"total": Measure(sum, total)})   amounts None, None     ->  {"total": None}
        measured([], {"rows": Measure(count, id)})                                  ->  {"rows": 0}

    A record with no value for the field is left out, as SQL's aggregates skip a NULL; over no
    value at all the answer is SQL's too (`Measure.over_no_rows`): a sum of nothing is no number,
    not 0.
    """
    answers: dict[str, Any] = {}
    for name, measure in measures.items():
        read = (field_value(record, measure.field) for record in records)
        values = [value for value in read if value is not None]
        if not values:
            answers[name] = measure.over_no_rows()
        elif (
            measure.argument is not None
        ):  # a percentile's fraction: no other function has one
            answers[name] = _percentile(values, measure.argument)
        else:
            answers[name] = MEASURES[measure.function](values)
    return answers


def _placed(value: Any) -> tuple[bool, Any]:
    """A value as the order places it: NULL before every value, as ascending puts it first.
    Descending reverses that, so NULL lands last — the placement the database's
    `NULLS FIRST` / `NULLS LAST` gives. The flag keeps `None` out of every comparison."""
    return (value is not None, value)


def in_order(records: list[Any], sorts: tuple[Sort, ...]) -> list[Any]:
    """The records in the criteria's order, one sort at a time from the last to the first, so
    an earlier sort wins over a later one — what a stable sort gives for free."""
    ordered = list(records)
    for sort in reversed(sorts):
        ordered.sort(
            key=lambda record: _placed(field_value(record, sort.field)),
            reverse=sort.descending,
        )
    return ordered


def past_cursor(records: list[Any], keys: CursorKeys, sorts: tuple[Sort, ...]) -> list[Any]:
    """The rows past the one a cursor names, compared the way the keyset compares them.

    The first sort that differs decides, in its own direction; a row equal on every key is the
    row the cursor was minted from and does not come back. NULL is placed as `_placed` places
    it, so a NULL key is past nothing ascending and everything with a value descending.
    """

    def beyond(record: Any) -> bool:
        """Whether `record` comes after the cursor — the first key that differs decides."""
        for value, sort in zip(keys.keys, sorts):
            mine, theirs = _placed(field_value(record, sort.field)), _placed(value)
            if mine == theirs:
                continue
            return bool(mine < theirs) if sort.descending else bool(mine > theirs)
        return False

    return [record for record in records if beyond(record)]


def leaves_of(
    buckets: list[Bucket], path: tuple[Any, ...] = ()
) -> list[tuple[tuple[Any, ...], Bucket]]:
    """The leaves of a bucket tree, each with the path of group values that leads to it — what
    `group_by` turns into one flat row per combination.

        [Bucket(value="BO", groups=[Bucket(value="LPZ"), Bucket(value="SCZ")])]
        ->  [(("BO", "LPZ"), <LPZ bucket>), (("BO", "SCZ"), <SCZ bucket>)]
    """
    flat = []
    for bucket in buckets:
        here = path + (bucket.value,)
        flat.extend(leaves_of(bucket.groups, here) if bucket.groups else [(here, bucket)])
    return flat


def _page_of_ids(
    rows: list[Any], criteria: Criteria, meta: Meta
) -> tuple[list[Any], str | None]:
    """The ids of the first page of a group, and the cursor to the next — what a bucket
    carries so a screen opens a group without a second query.

    Context: only filled when the criteria asked for a page; otherwise a bucket answers counts
    and measures alone, as the engine does.

    1. No page asked: no ids, no cursor.
    2. The criteria's order (or the aggregate's default), the identity appended as the last
       tie-breaker so the cursor names exactly one row.
    3. The rows sorted and cut to `criteria.limit`.
    Final: the ids of the page, and a cursor from the last one when more rows remain.
    """
    if not criteria.pagination.asked:
        return [], None
    sorts = criteria.order or Sort.parse(meta.default_order)
    if not any(sort.field == meta.identity for sort in sorts):
        sorts = sorts + (Sort(field=meta.identity, descending=sorts[0].descending),)
    ordered = in_order(rows, sorts)
    page = ordered[: criteria.limit]
    cursor = (
        criteria.pagination.next_from(page[-1], sorts)
        if page and len(ordered) > criteria.limit
        else None
    )
    return [getattr(record, meta.identity) for record in page], cursor


def group_of(record: Any, level: GroupingLevel, timezone: tzinfo) -> Any:
    """The value of the group a record falls in at a level: its field, or the date in it cut to the
    unit of time or the part the level asks for, on the clock of `timezone`."""
    value = field_value(record, level.field)
    cut = level.grain or level.part
    return value if cut is None else cut.of(value, timezone)


def first_of_each_group(
    records: list[Any], levels: tuple[GroupingLevel, ...], limit: int, timezone: tzinfo
) -> list[Any]:
    """The first `limit` records of every group of the deepest level, in the order they come, the
    groups by their values — a group of no value first.

        invoices by number, (state,), 2   ->  [the first two draft ones, the first two open ones, …]
    """
    groups: dict[tuple[Any, ...], list[Any]] = {}
    for record in records:
        path = tuple(_placed(group_of(record, level, timezone)) for level in levels)
        groups.setdefault(path, []).append(record)
    return [record for path in sorted(groups) for record in groups[path][:limit]]


def _rows_by_value(
    rows: list[Any], level: GroupingLevel, meta: Meta, where: Any, timezone: tzinfo
) -> dict[Any, list[Any]]:
    """The rows of each group of a level, by the group's value, in the order each value is met —
    then, for a level that fills, the values no row has, as groups of nothing."""
    groups: dict[Any, list[Any]] = {}
    for record in rows:
        groups.setdefault(group_of(record, level, timezone), []).append(record)
    if level.fill:
        field = meta.field(level.field)
        for value in Aggregation.axis_values(
            level, field.choices, field.type.value == "boolean", where, timezone
        ):
            groups.setdefault(value, [])
    return groups


class _Measured:
    """What `having` is evaluated against: the numbers a group folded, as attributes."""

    def __init__(self, **values: Any) -> None:
        """Each measure by name: `_Measured(total=120, count=3).total  ->  120`."""
        self.__dict__.update(values)


def bucket_tree(
    rows: list[Any],
    grouping: Grouping,
    criteria: Criteria,
    levels: tuple[GroupingLevel, ...],
    meta: Meta,
    where: Any,
    timezone: tzinfo,
) -> list[Bucket]:
    """One level of groups and the levels below it, with the having — its values already read
    (`Meta.accept_measures`) — and the order the database would apply, dates read on the clock of
    `timezone`.

    1. The rows of each group (`_rows_by_value`), and its measures.
    2. A group the having leaves out is not told.
    3. What opens it, a plain reading of its rows: the criteria with its value, or its range of
       time, as a condition — with none for a part of a date, which no condition says.
    4. The ids of its first page, on the deepest level alone: a group above another shows the
       groups below it, not rows, as the database does.
    Final: the groups, in the grouping's order.
    """
    if not levels:
        return []
    level, rest = levels[0], levels[1:]
    field = meta.field(level.field)
    having = grouping.where_measures
    buckets: list[Bucket] = []
    for value, mine in _rows_by_value(rows, level, meta, where, timezone).items():
        measures = measured(mine, grouping.measures)
        if having is not None and not Evaluation.matches(
            _Measured(count=len(mine), **measures), having
        ):
            continue
        opens = criteria.model_copy(update={"grouping": Grouping()})
        if level.opens:
            its_own = Aggregation.opening(
                level.field,
                level,
                value,
                timezone,
                days=field.type is FieldType.DATE,
                text=field.type is FieldType.TEXT,
            )
            opens = opens.merged_with(Criteria(selection=its_own))
        ids, cursor = ([], None) if rest else _page_of_ids(mine, criteria, meta)
        buckets.append(
            Bucket(
                field=level.field,
                value=value,
                count=len(mine),
                measures=measures,
                criteria=opens,
                ids=ids,
                cursor=cursor,
                groups=bucket_tree(mine, grouping, opens, rest, meta, where, timezone),
                openable=level.opens,
            )
        )
    return Aggregation.in_order(
        buckets,
        grouping,
        level,
        lambda bucket: (bucket.value, {GROUP_COUNT: bucket.count, **bucket.measures}),
        field.choices,
    )
