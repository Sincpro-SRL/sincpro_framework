"""A day asked of a date-time: every instant of it, on the clock of whoever asks.

    in      approved_at <= 2026-10-31,        La Paz
    out     approved_at <  2026-11-01T04:00Z            the 31st, whole

    in      approved_at <= 2026-10-31T15:00
    out     the same                                    a moment is that moment

A person who asks for «until the 31st» counts what happened that night. Whether a value says a time
is what tells one question from the other, so both can be asked of the same field.
"""

from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any, TypeGuard

from sincpro_framework.ddd.criteria.domain.expression import (
    All,
    Any_,
    Condition,
    Expression,
    Operator,
)


def _is_day(value: Any) -> TypeGuard[date]:
    """Whether a value is a day and no moment: a `datetime` is a `date` too."""
    return isinstance(value, date) and not isinstance(value, datetime)


def _starts(day: date, timezone: tzinfo) -> datetime:
    """The instant a day starts on the clock of `timezone`, in UTC.

        _starts(date(2026, 10, 31), La_Paz)   ->  datetime(2026, 10, 31, 4, 0, tzinfo=UTC)

    Context: the first and the last days a calendar has start, on some clocks, outside of it: the
    first or the last instant there is stands for them.
    """
    try:
        return datetime.combine(day, time.min, tzinfo=timezone).astimezone(UTC)
    except OverflowError:
        edge = datetime.min if day.year == date.min.year else datetime.max
        return edge.replace(tzinfo=UTC)


def _ends(day: date, timezone: tzinfo) -> datetime:
    """The instant a day is over: the start of the next one, which is no longer it."""
    if day == date.max:
        return datetime.max.replace(tzinfo=UTC)
    return _starts(day + timedelta(days=1), timezone)


def whole_days(condition: Condition, timezone: tzinfo) -> Expression:
    """One condition over a date-time with each day it holds asked whole, and each moment exact.

        >  day                ->  >= the start of the next one
        >= day                ->  >= its start
        <  day                ->  <  its start
        <= day                ->  <  the start of the next one
        =  day                ->  >= its start and < the start of the next one
        != day                ->  <  its start or >= the start of the next one
        between day, day      ->  >= the start of the first and < the end of the last
        in [day, moment]      ->  = day, or = moment
        not in [day, moment]  ->  != day, and != moment

    Context: each day becomes its two instants before any store is asked, so an index over the
    column serves the question as it serves any range.

    1. No day among its values: the condition as it is.
    2. `between`: each bound on its own, a moment closing the range at itself.
    3. A list: one question per member. Nothing is no member of a list.
    Final: any other operator, by the table.
    """
    operator, value = condition.operator, condition.value
    listed = value if isinstance(value, list) else [value]
    if not any(_is_day(one) for one in listed):
        return condition

    def asked(over: Operator, compared: Any) -> Condition:
        """Another question about the same field."""
        return condition.model_copy(update={"operator": over, "value": compared})

    if operator is Operator.BETWEEN and len(listed) == 2:
        first, last = listed
        return All(
            all=[
                asked(Operator.GTE, _starts(first, timezone) if _is_day(first) else first),
                (
                    asked(Operator.LT, _ends(last, timezone))
                    if _is_day(last)
                    else asked(Operator.LTE, last)
                ),
            ]
        )

    if operator in (Operator.IN, Operator.NOT_IN):
        members = [one for one in listed if one is not None]
        if operator is Operator.IN:
            return Any_(
                any=[whole_days(asked(Operator.EQ, one), timezone) for one in members]
            )
        return All(all=[whole_days(asked(Operator.NE, one), timezone) for one in members])
    if not _is_day(value):
        return condition

    starts, ends = _starts(value, timezone), _ends(value, timezone)
    match operator:
        case Operator.GT:
            return asked(Operator.GTE, ends)
        case Operator.GTE | Operator.LT:
            return asked(operator, starts)
        case Operator.LTE:
            return asked(Operator.LT, ends)
        case Operator.EQ:
            return All(all=[asked(Operator.GTE, starts), asked(Operator.LT, ends)])
        case Operator.NE:
            return Any_(any=[asked(Operator.LT, starts), asked(Operator.GTE, ends)])
        case _:
            return condition
