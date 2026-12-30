"""What a grouping needs to list its groups: the range a filter holds a date field to, every value
of an axis that `fill` completes, the condition that opens a group, and the order the groups of a
level come back in.

`GroupingLevel(fill=True)` lists every value a level can take so a group with no rows is still a
group. Pure: the dates and the choices come in as arguments, the groups come out as values.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any

from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.criteria.domain.expression import (
    All,
    Any_,
    Condition,
    Expression,
    Operator,
)
from sincpro_framework.ddd.criteria.domain.grouping import (
    GROUP_COUNT,
    Grouping,
    GroupingLevel,
)
from sincpro_framework.ddd.criteria.domain.local_time import is_utc, local_time
from sincpro_framework.ddd.criteria.domain.values import PART_VALUES, Grain


def _as_datetime(value: Any, timezone: tzinfo) -> datetime:
    """A bound of a date range as the clock in `timezone` reads it, whatever it was written as.

        date(2026, 1, 1), UTC                       ->  datetime(2026, 1, 1, 0, 0)
        "2026-01-01T10:00:00+00:00", UTC            ->  datetime(2026, 1, 1, 10, 0)
        "2026-12-01T04:00:00+00:00", La Paz         ->  datetime(2026, 12, 1, 0, 0)   its midnight
        42                                          ->  InvalidCriteria

    Context: the axis is counted in calendar steps on the clock the groups are cut on
    (`local_time`), with no zone left to get in the way of comparing one bound with another.
    """
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if isinstance(value, datetime):
        return local_time(value, timezone)
    if isinstance(value, date):
        return datetime.combine(value, time.min)
    raise exceptions.InvalidCriteria(f"a date range is bounded by dates; got {value!r}")


def _met_by_every_row(expression: Expression | None) -> list[Expression]:
    """What every row must meet: the parts of an `all`, and of the ones inside it — a range is an
    `all` of its two ends —, or the expression alone.

        All([state = 'open', All([made_at >= …, made_at < …])])
            ->  [state = 'open', made_at >= …, made_at < …]
    """
    if expression is None:
        return []
    if not isinstance(expression, All):
        return [expression]
    return [one for part in expression.all for one in _met_by_every_row(part)]


def bounds_of(
    expression: Expression | None, field: str, timezone: tzinfo = UTC
) -> tuple[datetime, datetime] | None:
    """The range a filter holds a date field to, `[low, high)`, when it bounds both ends.

        in      All([made_at >= 2026-01-01, made_at < 2026-04-01]), "made_at"
        out     (2026-01-01, 2026-04-01)

    Each bound is read on the clock of `timezone` (`_as_datetime`). Only the conditions that
    every row must meet count — the parts of an `all` — and `between`
    is closed at both ends, so its upper bound is nudged to the instant after it. A filter that
    leaves either end open does not bound the field.

    1. The parts that every row must meet (`_met_by_every_row`).
    2. Each condition on `field`, whose every bound counts:
       2.1 `>=` or `>` says a low end (a `>` is taken as `>=`);
       2.2 `<` says a high end; `<=` the instant after its value;
       2.3 `between` says both, the high end the instant after its second value.
    Final: the last of the low ends and the first of the high ones, the range that meets them all —
    `None` when either end was not said.
    """
    lows: list[datetime] = []
    highs: list[datetime] = []
    for part in _met_by_every_row(expression):
        if not isinstance(part, Condition) or part.field != field:
            continue
        if part.operator in (Operator.GTE, Operator.GT):
            lows.append(_as_datetime(part.value, timezone))
        elif part.operator is Operator.LT:
            highs.append(_as_datetime(part.value, timezone))
        elif part.operator is Operator.LTE:
            highs.append(_as_datetime(part.value, timezone) + timedelta(microseconds=1))
        elif part.operator is Operator.BETWEEN and isinstance(part.value, list):
            lows.append(_as_datetime(part.value[0], timezone))
            highs.append(_as_datetime(part.value[1], timezone) + timedelta(microseconds=1))
    return (max(lows), min(highs)) if lows and highs else None


def _units(grain: Grain, first: date, after: date) -> list[str]:
    """The text of each unit of `grain` from the one that starts on `first` to the last that starts
    before `after`.

        _units(Grain.MONTH, date(2026, 7, 1), date(2026, 10, 1))   ->  ['2026-07', '2026-08', '2026-09']
    """
    labels: list[str] = []
    while first < after:
        labels.append(grain.label(first))
        first = grain.span.shift_on_calendar(first)
    return labels


def axis_values(
    level: GroupingLevel,
    choices: Sequence[Any],
    boolean: bool,
    where: Expression | None,
    timezone: tzinfo = UTC,
) -> list[Any]:
    """Every value a level can take, in ascending order.

        in      GroupingLevel(status, fill), choices ['open', 'paid', 'overdue']      →  all three
        in      GroupingLevel(made_at, part=month, fill)                              →  1 … 12
        in      GroupingLevel(made_at, grain=month, fill), where made_at in Q1        →  '2026-01' … '2026-03'

    A date grain needs the filter to bound the field at both ends — an axis with no ends has no
    «every» — and a year part needs it as well. Anything else with no known set of values is
    refused, naming what to do.

    1. A part:
       1.1 one with a fixed range (`PART_VALUES`) — every number of it, first to last;
       1.2 a year — every year the filter's bounds on the field cover, the upper bound
           exclusive; no bounds is `InvalidCriteria`.
    2. A grain — no bounds is `InvalidCriteria`; else from the lower bound snapped to its
       grain, one label per grain up to the last instant before the upper bound.
    3. A boolean: `[False, True]`.
    4. Choices: the choices, in the order given.
    Final: anything else has nothing to list — `InvalidCriteria`, naming what can be filled.
    """
    if level.part is not None:
        known = PART_VALUES[level.part]
        if known is not None:
            return list(range(known[0], known[1] + 1))
        span = bounds_of(where, level.field, timezone)
        if span is None:
            raise exceptions.InvalidCriteria(
                f"'{level.field}' filled by year needs the filter to bound it at both ends"
            )
        return list(range(span[0].year, (span[1] - timedelta(microseconds=1)).year + 1))

    if level.grain is not None:
        span = bounds_of(where, level.field, timezone)
        if span is None:
            raise exceptions.InvalidCriteria(
                f"'{level.field}' filled by {level.grain.value} needs the filter to bound it at "
                "both ends: the groups of an axis with no ends cannot be listed"
            )
        last = (span[1] - timedelta(microseconds=1)).date()
        return _units(level.grain, level.grain.snap(span[0].date()), last + timedelta(days=1))

    if boolean:
        return [False, True]
    if choices:
        return list(choices)
    raise exceptions.InvalidCriteria(
        f"'{level.field}' cannot be filled: it has no choices to list. Fill an enum, a boolean, "
        "a date part, or a date grain that the filter bounds"
    )


def opening(
    field: str,
    level: GroupingLevel,
    value: Any,
    timezone: tzinfo = UTC,
    days: bool = False,
    text: bool = False,
) -> Expression:
    """The condition on `field` that opens a group of `level` holding `value`: what to ask to see
    its rows.

        in   "encoding", GroupingLevel(encoding), "utf-8"
        out  Condition(encoding = 'utf-8')

        in   "registered_at", GroupingLevel(registered_at, grain=year), "2026"
        out  All([registered_at >= 2026-01-01T00:00:00, registered_at < 2027-01-01T00:00:00])

        in   …, "2026-12" by month, La Paz
        out  All([… >= 2026-12-01T04:00:00+00:00, … < 2027-01-01T04:00:00+00:00])
                                                    La Paz's midnights, as instants

        in   "due_on", GroupingLevel(due_on, grain=month), "2026-12", days=True
        out  All([due_on >= 2026-12-01, due_on < 2027-01-01])          days, not instants

        in   "written", GroupingLevel(written, grain=month), "2026-12", text=True
        out  Any([written starts with "2026-12"])     a date kept as text

        in   "registered_at", GroupingLevel(registered_at, grain=year), None
        out  Condition(registered_at = None)          the rows with no date: is null

    **Without a grain it is an equality; with a grain it CANNOT be.** The value of a cut group is
    the text of its unit — "2026" — and asking a date whether it equals "2026" cannot be
    answered: the model drops it as an unreadable value, the condition vanishes, and opening the
    group returns every record as if the cut never existed. The range is the calendar's, read
    back as the field holds it: a date field compares days, a date-time compares the instants
    where the caller's calendar turns.

    **The end is OUT**, and that is not a detail: with an inclusive `between`, a row saved at
    00:00:00 on the first of the next month would fall in both groups, and the counts of the
    levels would stop adding up to the parent's.

    1. No value, or no grain: an equality — `None` is the empty group, `is null`.
    2. The unit's first day, and the next unit's.
    3. A text that writes a date is not compared with one: it starts with the year, the month or
       the day the group is of — with one of the months of a quarter, of the days of a week.
    4. A date field: the two days. A date-time: their midnights in `timezone`, as UTC instants —
       with no zone written when the zone is UTC.
    Final: the half-open range `[start, end)`, its bounds in ISO: a group's criteria travels as
    JSON, and the model reads them back into dates when it accepts them.
    """
    if value is None or level.grain is None:
        return Condition(field=field, operator=Operator.EQ, value=value)
    first = level.grain.start(str(value))
    after = level.grain.span.shift_on_calendar(first)
    if text:
        written = {Grain.QUARTER: Grain.MONTH, Grain.WEEK: Grain.DAY}
        starts = _units(written.get(level.grain, level.grain), first, after)
        return Any_(
            any=[
                Condition(field=field, operator=Operator.STARTS_WITH, value=one)
                for one in starts
            ]
        )
    bounds: list[date] = [first, after]
    if not days:
        bounds = [datetime.combine(day, time.min) for day in bounds]
        if not is_utc(timezone):
            bounds = [
                datetime.combine(day, time.min, tzinfo=timezone).astimezone(UTC)
                for day in bounds
            ]
    low, high = (bound.isoformat() for bound in bounds)
    return All(
        all=[
            Condition(field=field, operator=Operator.GTE, value=low),
            Condition(field=field, operator=Operator.LT, value=high),
        ]
    )


def in_order[Group](
    groups: Iterable[Group],
    grouping: Grouping,
    level: GroupingLevel,
    read: Callable[[Group], tuple[Any, Mapping[str, Any]]],
    choices: Sequence[Any] = (),
) -> list[Group]:
    """The groups of one level in the grouping's order. `read` answers a group's own value and its
    numbers: `count`, and each measure by name. `choices` are the ones its field declares.

        nothing asked               ->  by its own value: 2026-01, 2026-02, 2026-03
        nothing asked, choices      ->  open, paid, cancelled, as declared
        order "-total"              ->  99, 10, and a group with no total last
        order "total"               ->  a group with no total, 10, 99
        order "-total", one filled  ->  99, 10, no total, the filled one
        order "-month", one filled  ->  2026-03, 2026-02 (filled), 2026-01

    1. By its own value — a choice where it is declared, any other after them; numbers as
       numbers, text as text, nothing last; values that cannot be compared with each other fall
       back to their text. It is the order when none is asked, and what breaks a tie when one is.
    2. One stable sort per key of the grouping's order, from the last to the first, so the first
       one wins: `count` or a measure, no number placed as a row's NULL is (first ascending, last
       descending); or its own value, by the place step 1 gave it. A key that names another level
       is that level's to apply.
    Final: the groups. Under an order that starts by a number, the ones `fill` added follow the
    ones that have rows: they have no number to be placed by.
    """
    entries = [(group, *read(group)) for group in groups]
    declared = {choice: position for position, choice in enumerate(choices)}

    def among_choices(value: Any) -> tuple[bool, int]:
        """Nothing goes last, and a choice where it is declared."""
        return value is None, declared.get(value, len(declared)) if declared else 0

    try:
        entries.sort(
            key=lambda one: (*among_choices(one[1]), 0 if one[1] is None else one[1])
        )
    except TypeError:
        entries.sort(key=lambda one: (*among_choices(one[1]), str(one[1])))
    place = {id(entry): position for position, entry in enumerate(entries)}
    folded = {GROUP_COUNT, *grouping.measures}
    applied = [
        one for one in grouping.order if one.field in folded or one.field == level.field
    ]
    for sort in reversed(applied):
        if sort.field in folded:
            entries.sort(
                key=lambda one, name=sort.field: (one[2][name] is not None, one[2][name]),
                reverse=sort.descending,
            )
        else:
            entries.sort(key=lambda one: place[id(one)], reverse=sort.descending)
    if applied and applied[0].field in folded:
        entries.sort(key=lambda one: one[2][GROUP_COUNT] == 0)
    return [group for group, _, _ in entries]
