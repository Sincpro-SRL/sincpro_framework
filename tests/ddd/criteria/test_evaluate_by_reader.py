"""`Evaluation.holds`: the in-memory filter over values read however the caller reads them — a column of a
row, a reference into a workflow's results — with the same answers `Evaluation.matches` gives an object.
"""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from sincpro_framework.ddd import (
    Criteria,
)
from sincpro_framework.ddd.criteria import (
    Evaluation,
    ResolutionContext,
)

ROW = {"state": "posted", "total": 12_000, "tags": ["vip"], "partner": None}


def _where(raw: dict) -> Criteria:
    return Criteria.model_validate({"selection": raw})


def test_a_condition_reads_its_field_through_the_reader():
    criteria = _where({"field": "total", "operator": ">=", "value": 10_000})

    assert Evaluation.holds(criteria.expression, ROW.get)


def test_all_any_and_not_compose_as_they_do_for_matches():
    criteria = _where(
        {
            "all": [
                {"field": "state", "operator": "=", "value": "posted"},
                {"any": [{"field": "tags", "operator": "contains", "value": "vip"}]},
                {"negate": {"field": "total", "operator": "<", "value": 100}},
            ]
        }
    )

    assert Evaluation.holds(criteria.expression, ROW.get)


def test_a_missing_value_fails_every_operator_but_is_null_as_in_sql():
    assert not Evaluation.holds(
        _where({"field": "partner", "operator": "=", "value": 1}).expression, ROW.get
    )
    assert Evaluation.holds(
        _where({"field": "partner", "operator": "is null", "value": True}).expression, ROW.get
    )


def test_no_filter_holds_for_everything():
    assert Evaluation.holds(None, ROW.get)


TEN_AT_NIGHT_ON_THE_NINTH = ResolutionContext(
    now=datetime(2026, 1, 10, 2, tzinfo=UTC), timezone=ZoneInfo("America/La_Paz")
)


@pytest.mark.parametrize(
    ("condition", "held", "holds"),
    [
        (
            {"operator": ">=", "value": {"$": "today"}},
            datetime(2026, 1, 9, 4, tzinfo=UTC),
            True,
        ),
        (
            {"operator": ">=", "value": {"$": "today"}},
            datetime(2026, 1, 9, 3, tzinfo=UTC),
            False,
        ),
        (
            {"operator": "<=", "value": {"$": "today"}},
            datetime(2026, 1, 10, 3, 59, tzinfo=UTC),  # 23:59 of the ninth there
            True,
        ),
        (
            {"operator": "=", "value": {"$": "today"}},
            datetime(2026, 1, 10, 4, tzinfo=UTC),
            False,
        ),
        (
            {"operator": "in", "value": [{"$": "today"}]},
            datetime(2026, 1, 9, 15, tzinfo=UTC),
            True,
        ),
        (
            {"operator": "not in", "value": [{"$": "today"}]},
            datetime(2026, 1, 9, 15, tzinfo=UTC),
            False,
        ),
        ({"operator": "=", "value": {"$": "today"}}, date(2026, 1, 9), True),
        ({"operator": "=", "value": {"$": "now"}}, date(2026, 1, 9), True),
        (
            {"operator": "<", "value": {"$": "now"}},
            datetime(2026, 1, 10, 1, tzinfo=UTC),
            True,
        ),
        (
            {"operator": "between", "value": {"$": "period", "name": "this_month"}},
            datetime(2026, 1, 1, 3, tzinfo=UTC),  # 31 December at 23:00 there
            False,
        ),
        ({"operator": ">=", "value": {"$": "today"}}, None, False),
    ],
)
def test_a_day_of_the_clock_is_compared_as_the_field_holds_it(condition, held, holds):
    """A day against a date-time is the whole of it in the zone of whoever asks, and a moment against
    a day is the day it is there."""
    asked = _where({"field": "at", **condition}).expression

    assert Evaluation.holds(asked, {"at": held}.get, TEN_AT_NIGHT_ON_THE_NINTH) is holds


def test_a_moment_that_says_no_zone_is_of_the_day_it_writes():
    """Whatever the clock of whoever asks, and of the machine that answers."""
    asked = _where(
        {"field": "due", "operator": "=", "value": {"$": "param", "name": "moment"}}
    ).expression
    in_tokyo = ResolutionContext(
        now=datetime(2026, 1, 10, 2, tzinfo=UTC),
        timezone=ZoneInfo("Asia/Tokyo"),
        params={"moment": datetime(2026, 1, 10, 20)},
    )

    assert Evaluation.holds(asked, {"due": date(2026, 1, 10)}.get, in_tokyo)
