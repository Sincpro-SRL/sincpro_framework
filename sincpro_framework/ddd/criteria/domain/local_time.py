"""An instant read on the caller's clock: what a date grain or a date part cuts.

A row stores an instant; a person reads a date. An order placed at 02:00 UTC on 1 December was
placed on 30 November in La Paz (UTC-4), so «sales by month» seen from La Paz counts it in
November. A grain or a part over a date-time is therefore taken on the time zone of the call — the
context's `timezone`, the same one `today` is read on — and never on the database server's.

One conversion, read in three places that therefore cannot disagree:

- the in-memory store, when it takes a part of a date (`Part.of`),
- SQLite, where `Database` registers `local_text` as the function `sincpro_local_time`,
- the bounds of a date group's range, which go back from the caller's calendar to instants.

PostgreSQL and DuckDB convert with their own `timezone()` and the IANA database they carry.

Context: a stored date-time with no zone is UTC, the convention every write of the framework
follows. A `date` has no instant and no zone: it is the same day everywhere and is never moved.
"""

from datetime import UTC, date, datetime, tzinfo
from zoneinfo import ZoneInfo

LOCAL_TIME_FUNCTION = "sincpro_local_time"
"""The name SQLite's connections are given `local_text` under, for the translator to call."""

STORED_FORMAT = "%Y-%m-%d %H:%M:%S.%f"
"""How SQLite holds a date-time, and how `local_text` answers one: `strftime` reads it back."""


def is_utc(timezone: tzinfo) -> bool:
    """Whether a zone reads every instant as UTC does — the stored clock, nothing to convert.

    in      datetime.UTC                 →  out  True
    in      ZoneInfo("UTC")              →  out  True     the context's default, by name
    in      ZoneInfo("America/La_Paz")   →  out  False
    """
    return timezone is UTC or getattr(timezone, "key", None) in ("UTC", "Etc/UTC")


def day_of(moment: datetime, timezone: tzinfo) -> date:
    """The day a moment falls on, on the clock of `timezone`. The day it writes when it says no
    zone, or when the clock is UTC's, the one there is when nobody said theirs.

    in      datetime(2026, 3, 14, 2, tzinfo=UTC), La Paz                →  date(2026, 3, 13)
    in      datetime(2026, 3, 14, 2), La Paz                            →  date(2026, 3, 14)
    in      datetime(2026, 3, 14, 0, 30, tzinfo=+04:00), UTC            →  date(2026, 3, 14)
    """
    if moment.tzinfo is None or is_utc(timezone):
        return moment.date()
    return moment.astimezone(timezone).date()


def local_time[D: date](value: D, timezone: tzinfo) -> D:
    """An instant as the clock in `timezone` reads it; a `date` as it is.

    in      datetime(2026, 12, 1, 2, 0), La Paz                    →  datetime(2026, 11, 30, 22, 0)
    in      datetime(2026, 12, 1, 2, 0, tzinfo=UTC), La Paz        →  datetime(2026, 11, 30, 22, 0)
    in      date(2026, 12, 1), La Paz                              →  date(2026, 12, 1)

    Context: the answer has no zone, as a wall clock has none — it is what a calendar cuts. A
    value with no zone is read as UTC.
    """
    if not isinstance(value, datetime):
        return value
    instant = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return instant.astimezone(timezone).replace(tzinfo=None)


def local_text(stored: str | None, zone: str) -> str | None:
    """A date-time as SQLite stores it, read on the clock of the IANA zone `zone` — the function
    SQLite's connections are given, so `strftime` cuts the caller's calendar.

    in      "2026-12-01 02:00:00.000000", "America/La_Paz"   →  "2026-11-30 22:00:00.000000"
    in      "2026-12-01T02:00:00+00:00", "America/La_Paz"    →  "2026-11-30 22:00:00.000000"
    in      None, "America/La_Paz"                           →  None

    Context: `NULL` stays `NULL`, as a function over a column answers.
    """
    if stored is None:
        return None
    return local_time(datetime.fromisoformat(stored), ZoneInfo(zone)).strftime(STORED_FORMAT)
