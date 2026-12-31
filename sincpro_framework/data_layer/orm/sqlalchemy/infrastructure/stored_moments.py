"""A moment in a table the framework writes by itself — a key, a claim, a token, a grant —: UTC with
no zone, alike on every engine."""

from datetime import UTC, datetime
from typing import overload


@overload
def stored_moment(moment: datetime) -> datetime: ...


@overload
def stored_moment(moment: None) -> None: ...


def stored_moment(moment: datetime | None) -> datetime | None:
    """`moment` as the table holds it: in UTC, with no zone.

    stored_moment(datetime(2026, 1, 5, 9, 0, tzinfo=<UTC-4>))   ->  datetime(2026, 1, 5, 13, 0)
    """
    return None if moment is None else moment.astimezone(UTC).replace(tzinfo=None)


@overload
def read_moment(moment: datetime) -> datetime: ...


@overload
def read_moment(moment: None) -> None: ...


def read_moment(moment: datetime | None) -> datetime | None:
    """A moment read from the table: the same one, saying it is UTC."""
    return None if moment is None else moment.replace(tzinfo=UTC)
