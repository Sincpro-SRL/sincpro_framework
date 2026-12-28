"""One comparison, the way the translator would have SQL answer it."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.criteria.domain.accents import fold
from sincpro_framework.ddd.criteria.domain.expression import Operator


def _is_empty_list(value: Any) -> bool:
    """Whether a value is `[]` — what turns `= []` and `!= []` into the empty-list question,
    where a missing list (`None`) and an empty one count as the same."""
    return isinstance(value, list) and not value


def _instant(value: Any) -> Any:
    """A datetime written with no zone, read as UTC — as a database reads one compared with a
    column that has zones —; anything else as it is, each member of a list on its own.

        _instant(datetime(2026, 3, 14, 15))   ->  datetime(2026, 3, 14, 15, tzinfo=UTC)
    """
    if isinstance(value, list):
        return [_instant(one) for one in value]
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _asks_an_instant(value: Any) -> bool:
    """Whether a condition compares with a datetime, or with a list of them."""
    first = value[0] if isinstance(value, list) and value else value
    return isinstance(first, datetime)


def compare(actual: Any, operator: Operator, value: Any) -> bool:
    """One comparison, the way the translator would have SQL answer it.

        compare(3, Operator.GT, 1)                    ->  True
        compare(None, Operator.GT, 1)                 ->  False    # NULL compares to nothing
        compare(None, Operator.IS_NULL, True)         ->  True
        compare(None, Operator.EQ, [])                ->  True     # the empty-list question,
        compare([], Operator.EQ, [])                  ->  True     # both spellings
        compare(None, Operator.NOT_IN, [])            ->  True     # nobody is left out by none
        compare("Sincpro SRL", Operator.LIKE, "pro")  ->  True     # contained, any case
        compare("Impresión", Operator.LIKE, "impresion") -> True   # and any accent
        compare(5, Operator.BETWEEN, [1, 5])          ->  True     # closed at both ends
        compare(noon in UTC, Operator.GT, eleven with no zone)  ->  True   # read as UTC

    1. `IS_NULL`: a true value asks for `None`, a false one for anything else.
    2. `EQ` / `NE` with `[]`: the empty-list question — `None` and `[]` are both empty.
       `NOT_IN` with `[]`: nothing to leave out, so every record answers, as SQL's do.
    3. Any other operator over `None`: `False`, as SQL's `NULL` answers.
    4. Datetimes: the ones with no zone read as UTC, on both sides (`_instant`).
    5. The operator, in Python:
       5.1 `EQ`, `NE`, `GT`, `GTE`, `LT`, `LTE` — the comparison itself;
       5.2 `IN`, `NOT_IN` — the actual among the values or not;
       5.3 `BETWEEN` — between both values, inclusive;
       5.4 `LIKE` — the value inside the actual, `STARTS_WITH` — the actual begins with it,
           both as text, in any case and without accents (`fold`);
       5.5 `CONTAINS`, `NOT_CONTAINS` — the value among the actual's members, or not.
    Final: an operator with none of those is `InvalidCriteria`.
    """
    if operator is Operator.IS_NULL:
        return (actual is None) if value else (actual is not None)

    if operator is Operator.EQ and _is_empty_list(value):
        return actual is None or actual == []
    if operator is Operator.NE and _is_empty_list(value):
        return actual is not None and actual != []
    if operator is Operator.NOT_IN and not value:
        return True

    if actual is None:
        return False

    if _asks_an_instant(value):
        actual, value = _instant(actual), _instant(value)
    match operator:
        case Operator.EQ:
            return actual == value
        case Operator.NE:
            return actual != value
        case Operator.IN:
            return actual in value
        case Operator.NOT_IN:
            return actual not in value
        case Operator.GT:
            return actual > value
        case Operator.GTE:
            return actual >= value
        case Operator.LT:
            return actual < value
        case Operator.LTE:
            return actual <= value
        case Operator.BETWEEN:
            return value[0] <= actual <= value[1]
        case Operator.LIKE:
            return fold(str(value)) in fold(str(actual))
        case Operator.STARTS_WITH:
            return fold(str(actual)).startswith(fold(str(value)))
        case Operator.CONTAINS:
            return value in actual
        case Operator.NOT_CONTAINS:
            return value not in actual
        case _:
            raise exceptions.InvalidCriteria(
                f"no in-memory evaluation for operator '{operator}'"
            )


def _comparator(operator: Operator, value: Any) -> Callable[[Any], bool]:
    """The operator over the value, as a function of what each record holds — a datetime already
    with its zone."""
    if operator is Operator.IS_NULL:
        if value:
            return lambda actual: actual is None
        return lambda actual: actual is not None
    if operator is Operator.EQ and _is_empty_list(value):
        return lambda actual: actual is None or actual == []
    if operator is Operator.NE and _is_empty_list(value):
        return lambda actual: actual is not None and actual != []
    if operator is Operator.NOT_IN and not value:
        return lambda actual: True
    match operator:
        case Operator.EQ:
            return lambda actual: actual is not None and actual == value
        case Operator.NE:
            return lambda actual: actual is not None and actual != value
        case Operator.IN:
            return lambda actual: actual is not None and actual in value
        case Operator.NOT_IN:
            return lambda actual: actual is not None and actual not in value
        case Operator.GT:
            return lambda actual: actual is not None and actual > value
        case Operator.GTE:
            return lambda actual: actual is not None and actual >= value
        case Operator.LT:
            return lambda actual: actual is not None and actual < value
        case Operator.LTE:
            return lambda actual: actual is not None and actual <= value
        case Operator.BETWEEN:
            low, high = value[0], value[1]
            return lambda actual: actual is not None and low <= actual <= high
        case Operator.LIKE:
            folded = fold(str(value))
            return lambda actual: actual is not None and folded in fold(str(actual))
        case Operator.STARTS_WITH:
            folded = fold(str(value))
            return lambda actual: actual is not None and fold(str(actual)).startswith(folded)
        case Operator.CONTAINS:
            return lambda actual: actual is not None and value in actual
        case Operator.NOT_CONTAINS:
            return lambda actual: actual is not None and value not in actual
    raise exceptions.InvalidCriteria(f"no in-memory evaluation for operator '{operator}'")


def comparator(operator: Operator, value: Any) -> Callable[[Any], bool]:
    """`compare` with the operator and the value decided once: the function a compiled filter
    calls for every record, answering exactly as `compare(actual, operator, value)` does.

        comparator(Operator.GT, 1)(3)                  ->  True
        comparator(Operator.GT, 1)(None)               ->  False    NULL compares to nothing
        comparator(Operator.LIKE, "PRO")("Sincpro")    ->  True     the value folded once

    Context: what `compare` asks of every record — which operator, whether the value is the empty
    list, the value's lower case, whether it is a datetime — does not change between records, so
    it is asked here once.
    """
    if not _asks_an_instant(value):
        return _comparator(operator, value)
    answered = _comparator(operator, _instant(value))
    return lambda actual: answered(_instant(actual))
