"""A SQLite database as the file it is: opened so that what is written in it is on the disk, and
copied whole while somebody uses it.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

from sincpro_framework.entrypoints.desktop.core.infrastructure.whole_files import (
    once_nobody_has_it,
)


def open_database(database: Path, timeout: float = 5.0) -> closing[sqlite3.Connection]:
    """A database for a `with`, whose changes are on the disk for real on macOS too: there SQLite
    asks it only when it is told."""
    opened = sqlite3.connect(database, timeout)
    opened.execute("pragma fullfsync = on")
    return closing(opened)


def copy_database(database: Path, copy: Path) -> None:
    """One database copied whole, while it is used.

    1. Into a file with another name, by SQLite's backup.
    2. As one file alone, with no write-ahead log beside it, and read from end to end.
    Final: it takes its name, so a copy that has it is good.
    """
    part = copy.with_name(f"{copy.name}.part")
    # A database that was in write-ahead mode may leave its log beside it: macOS's SQLite does.
    parts = [part, *(part.with_name(f"{part.name}{end}") for end in ("-wal", "-shm"))]
    for file in parts:
        file.unlink(missing_ok=True)
    try:
        with open_database(database) as origin, open_database(part) as destination:
            origin.backup(destination)
            destination.execute("pragma journal_mode = delete")
            (verdict,) = destination.execute("pragma quick_check(1)").fetchone()
        if verdict != "ok":
            damaged = sqlite3.DatabaseError(f"{database.name}: {verdict}")
            damaged.sqlite_errorcode = sqlite3.SQLITE_CORRUPT
            raise damaged
        once_nobody_has_it(lambda: part.replace(copy))
    finally:
        for file in parts:
            file.unlink(missing_ok=True)
