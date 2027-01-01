"""A value as a field of each type compares it, whatever it was written as — and the ones no
field of that type could hold, which never reach a database.

    INTEGER.read("1000")    ->  1000
    INTEGER.read("seven")   ->  Unreadable
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.entity.entity_meta import OPERATORS_BY_TYPE, FieldType

COMPARED = [
    kind
    for kind, operators in OPERATORS_BY_TYPE.items()
    if operators and kind is not FieldType.TEXT_LIST
]
TOKEN = UUID("0192f3a4-0000-7000-8000-000000000001")
NOON = datetime(2026, 3, 14, 12)


@pytest.mark.parametrize(
    ("kind", "written", "read"),
    [
        (FieldType.INTEGER, "1000", 1000),
        (FieldType.INTEGER, 1000, 1000),
        (FieldType.INTEGER, 7.5, 7.5),
        (FieldType.INTEGER, True, 1),
        (FieldType.NUMBER, "1.5", 1.5),
        (FieldType.NUMBER, Decimal("1.50"), Decimal("1.50")),
        (FieldType.BOOLEAN, "Yes", True),
        (FieldType.BOOLEAN, "no", False),
        (FieldType.BOOLEAN, 1, True),
        (FieldType.DATE, "2026-03-14", date(2026, 3, 14)),
        (FieldType.DATE, NOON, date(2026, 3, 14)),
        (FieldType.DATE, "2026-03-14T12:00:00", date(2026, 3, 14)),
        (FieldType.DATETIME, "2026-03-14T12:00:00", NOON),
        (FieldType.DATETIME, NOON, NOON),
        (FieldType.UUID, str(TOKEN), TOKEN),
        (FieldType.UUID, TOKEN, TOKEN),
        (FieldType.TEXT, "labs", "labs"),
        (FieldType.TEXT, 7, "7"),
        (FieldType.TEXT, date(2026, 3, 14), "2026-03-14"),
        (FieldType.TRANSLATED, "labs", "labs"),
    ],
)
def test_a_value_is_read_as_what_the_field_holds(kind, written, read):
    answered = kind.read(written)

    assert (answered, type(answered)) == (read, type(read))


@pytest.mark.parametrize("day", [date(2026, 3, 14), "2026-03-14"])
def test_a_day_asked_of_a_date_time_is_its_midnight_where_it_was_asked(day):
    asked = FieldType.DATETIME.read(day, ZoneInfo("America/La_Paz"))

    assert asked == datetime(2026, 3, 14, 4, tzinfo=UTC)


@pytest.mark.parametrize(
    "moment", [datetime(2026, 3, 14, 2, tzinfo=UTC), "2026-03-14T02:00:00Z"]
)
def test_a_moment_asked_of_a_date_is_the_day_it_falls_on_where_it_was_asked(moment):
    asked = FieldType.DATE.read(moment, ZoneInfo("America/La_Paz"))

    assert asked == date(2026, 3, 13)


@pytest.mark.parametrize(
    ("kind", "written"),
    [
        *((kind, written) for kind in COMPARED for written in (None, ["7"], {"a": 1})),
        (FieldType.INTEGER, "seven"),
        (FieldType.INTEGER, "7.5"),
        (FieldType.INTEGER, float("nan")),
        (FieldType.NUMBER, "nan"),
        (FieldType.NUMBER, Decimal("nan")),
        (FieldType.BOOLEAN, 7),
        (FieldType.DATE, 7),
        (FieldType.DATE, "tomorrow"),
        (FieldType.DATETIME, True),
        (FieldType.UUID, 7),
        (FieldType.UUID, "7"),
        (FieldType.TEXT, True),
        (FieldType.TEXT, "a\0b"),
        (FieldType.TEXT, "gracias \ud83d"),  # cut in the middle of an emoji
    ],
)
def test_a_value_the_field_could_not_hold_is_unreadable(kind, written):
    with pytest.raises(exceptions.Unreadable):
        kind.read(written)
