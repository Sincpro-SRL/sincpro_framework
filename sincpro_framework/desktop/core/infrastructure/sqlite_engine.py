"""What SQLite is asked for when it is the database of a customer, and not the one of a test."""

from datetime import UTC
from typing import Any

from sqlalchemy import DateTime, Dialect, Engine, event
from sqlalchemy.dialects import sqlite


class _InstantWithItsZone(sqlite.DATETIME):
    """An instant is written as UTC reads it, as every `Database` does, and read with that zone.

        2026-01-09T20:00-04:00   ->  "2026-01-10 00:00:00.000000", in a row and in a filter
                                 ->  2026-01-10T00:00Z, read from a `DateTime(timezone=True)`
                                 ->  2026-01-10T00:00, read from a `DateTime`

    Context: SQLite stores text, and SQLAlchemy reads it with no zone. A screen takes that for the
    hour of its own clock: in La Paz, a sale of 20:00 is shown at 00:00.
    """

    def bind_processor(self, dialect: Dialect) -> Any:
        written: Any = super().bind_processor(dialect)

        def as_utc_reads_it(value: Any) -> Any:
            has_a_zone = getattr(value, "tzinfo", None) is not None
            return written(value.astimezone(UTC) if has_a_zone else value)

        return as_utc_reads_it

    def result_processor(self, dialect: Dialect, coltype: Any) -> Any:
        read: Any = super().result_processor(dialect, coltype)
        if not self.timezone:
            return read

        def with_its_zone(value: Any) -> Any:
            moment = read(value)
            return None if moment is None else moment.replace(tzinfo=UTC)

        return with_its_zone


def _commit_on_the_disk(connection: Any, _record: Any) -> None:
    """What was committed is on the disk, whatever the power does next: SQLite's own default, except
    on macOS, where the disk itself has to be asked. Said on every new connection, because the
    setting lives on it.

    Context: asking takes some 4 ms for each commit, 12 in the mode a new file has: only the one a
    program opened, which is in write-ahead mode, pays for it. The SQLite of macOS, which some
    Pythons use, asks for the order alone: a cut may take the last commits, and never damages the
    file.
    """
    cursor = connection.cursor()
    cursor.execute("PRAGMA synchronous=FULL")
    if cursor.execute("PRAGMA journal_mode").fetchone() == ("wal",):
        cursor.execute("PRAGMA fullfsync=ON")
    cursor.close()


def store_for_a_customer(engine: Engine) -> None:
    """Prepare an engine that has just been made: its commits are on the disk, and an instant is read
    with its zone. Nothing of it reaches the other engines of the process."""
    event.listen(engine, "connect", _commit_on_the_disk)
    engine.dialect.colspecs = {**engine.dialect.colspecs, DateTime: _InstantWithItsZone}
