"""A moment in a table the framework writes by itself: UTC with no zone, whatever zone it came in."""

from datetime import UTC, datetime, timedelta, timezone

from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.stored_moments import (
    read_moment,
    stored_moment,
)


def test_a_moment_is_held_in_utc_and_read_back_as_the_same_one():
    in_la_paz = datetime(2026, 1, 5, 9, 0, tzinfo=timezone(timedelta(hours=-4)))

    held = stored_moment(in_la_paz)

    assert held == datetime(2026, 1, 5, 13, 0)
    assert read_moment(held) == in_la_paz
    assert read_moment(held).tzinfo is UTC


def test_no_moment_is_no_moment():
    assert stored_moment(None) is None and read_moment(None) is None
