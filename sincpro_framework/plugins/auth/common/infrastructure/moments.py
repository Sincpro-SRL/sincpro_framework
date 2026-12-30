"""A moment in a table of auth: UTC with no zone, as every store of it is written."""

from datetime import UTC, datetime


def stored_moment(moment: datetime | None) -> datetime | None:
    """A moment as the tables keep it: UTC, no zone."""
    return None if moment is None else moment.astimezone(UTC).replace(tzinfo=None)


def read_moment(moment: datetime | None) -> datetime | None:
    """A moment read back: UTC, with its zone."""
    return None if moment is None else moment.replace(tzinfo=UTC)
