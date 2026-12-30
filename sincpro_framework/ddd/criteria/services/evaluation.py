"""The filter language answered in memory, over records already in hand.

The same `Expression` the adapter translates to SQL, evaluated with `getattr` and a comparison. Two
reasons it exists: a criteria can be tested without a database, and a collection can narrow itself
by the same filter a caller would send — `page.filtered_by(...)`.

**It agrees with SQL, including where SQL is odd.** A `NULL` compared with anything is neither true
nor false in SQL, so the row is excluded; here a `None` fails every operator except `is null` and
the empty-list question, which the translator also special-cases. The test that runs one criteria
through both evaluators and compares the sets is what holds this true.

Values are expected as the field's own type. A condition that arrived as text from a URL goes
through `Meta.accept` first, which is what reads `"1000"` into `1000`.
"""

from collections.abc import Callable
from datetime import date, datetime, tzinfo
from functools import partial
from typing import Any

from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.criteria.domain.expression import (
    All,
    Any_,
    Condition,
    Expression,
    Not,
    Through,
)
from sincpro_framework.ddd.criteria.domain.local_time import day_of
from sincpro_framework.ddd.criteria.domain.resolution import ResolutionContext
from sincpro_framework.ddd.criteria.domain.values import FromField
from sincpro_framework.ddd.criteria.services.comparison import compare
from sincpro_framework.ddd.criteria.services.dynamic_values import has_dynamic_values, resolve
from sincpro_framework.ddd.criteria.services.programs import held, program_of, reader
from sincpro_framework.ddd.criteria.services.whole_days import whole_days


def _on_the_clock(condition: Condition, actual: Any, timezone: tzinfo) -> Expression:
    """What a clock was read to, as the field's own value compares with it: a day against a
    date-time is the whole of it in `timezone` (`whole_days`), a moment against a day is the day it
    falls on there — as a store reads both (`FieldMeta.read`).

        _on_the_clock(at <= date(2026, 1, 10), datetime(2026, 1, 9, 14), La_Paz)
            ->  at < datetime(2026, 1, 11, 4, 0, tzinfo=UTC)
        _on_the_clock(at = datetime(2026, 1, 10, 2, tzinfo=UTC), date(2026, 1, 9), La_Paz)
            ->  at = date(2026, 1, 9)
    """
    if isinstance(actual, datetime):
        return whole_days(condition, timezone)
    if not isinstance(actual, date):
        return condition

    def day(value: Any) -> Any:
        """The day a moment falls on; anything else as it is."""
        return day_of(value, timezone) if isinstance(value, datetime) else value

    asked = condition.value
    read = [day(one) for one in asked] if isinstance(asked, list) else day(asked)
    return condition.model_copy(update={"value": read})


def holds(
    expression: Expression | None,
    read: Callable[[str], Any],
    resolution: ResolutionContext | None = None,
) -> bool:
    """Whether the filter holds over values `read` answers by field name — a column of a row,
    a path into a workflow's results.

        in      {"size": 3}.get, Condition(size, GT, 1)                  →  True
        in      anything, None                                          →  True   no filter

    With a `resolution`, a dynamic value is read when its condition is reached and not before,
    so `all` and `any` still stop at the first part that decides and a value that is out of
    reach is never asked for.

    1. With nothing to read lazily — no resolution, or no dynamic value — the filter's compiled
       program answers (`program_of`). Otherwise, walking the tree:
    1.1 No filter holds.
    2. A condition:
       2.1 with a `resolution` and a dynamic value, it is resolved and asked again, plain: a day
           or a moment as the field compares with it, on the resolution's clock (`_on_the_clock`);
       2.2 a `FromField` value is the other field's, read — a `None` there never holds;
       2.3 the field's value compared with the value by the operator (`compare`).
    3. `All` — every part holds, stopping at the first that does not.
    4. `Any_` — one part holds, stopping at the first that does.
    5. `Not` — the part does not hold.
    6. `Through` — some record the relation holds answers the selection; none held, none does.
    Final: anything else is not a filter — `InvalidCriteria`.
    """
    if resolution is None or not has_dynamic_values(expression):
        return program_of(expression)(read)
    match expression:
        case None:
            return True
        case Condition():
            if has_dynamic_values(expression):
                actual = read(expression.field)
                resolved = resolve(expression, resolution)
                if resolved is not None:
                    resolved = resolved.mapped(
                        lambda leaf: _on_the_clock(leaf, actual, resolution.timezone)
                    )
                return holds(resolved, read)
            value = expression.value
            if isinstance(value, FromField):
                value = read(value.name)
                if value is None:
                    return False
            return compare(read(expression.field), expression.operator, value)
        case All():
            return all(holds(part, read, resolution) for part in expression.all)
        case Any_():
            return any(holds(part, read, resolution) for part in expression.any)
        case Not():
            return not holds(expression.negate, read, resolution)
        case Through():
            return any(
                holds(expression.selection, reader(one), resolution)
                for one in held(read(expression.through))
            )
    raise exceptions.InvalidCriteria(f"not a filter expression: {expression!r}")


def matches(record: Any, expression: Expression | None) -> bool:
    """Whether this record answers the filter.

        in      Thing(size=3), Condition(size, GT, 1)                    →  True
        in      Thing(size=3), All([size > 1, Not(size == 3)])          →  False
        in      anything, None                                          →  True   no filter

    >>> matches(thing, criteria.expression)
    True
    """
    return program_of(expression)(partial(getattr, record))
