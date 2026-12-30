"""The databases of an installation and their copies, made and put back with SQLite's own backup.

    copies = DatabaseCopies(folders)
    made = copies.make(of="3.5.0", before="4.0.0")
        ->  {"main.sqlite3": "main_of_3.5.0_before_4.0.0.sqlite3"}
    copies.put_back(made)

Context: the backup reads what is still in the write-ahead log, which a copy of the file would miss,
and writes in one transaction, so a cut while a copy is put back leaves something to put it back
over. A database is never renamed nor deleted: the project has it open, and Windows refuses both.
"""

import errno
import os
import sqlite3
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing
from datetime import datetime
from pathlib import Path

from sincpro_framework.desktop.core.domain.contract import FailureCode
from sincpro_framework.desktop.core.domain.database_copy import UNKNOWN, DatabaseCopy
from sincpro_framework.desktop.core.domain.folders import DATABASE, DesktopFolders
from sincpro_framework.desktop.core.domain.version import ProgramVersion
from sincpro_framework.desktop.core.infrastructure.whole_files import once_nobody_has_it
from sincpro_framework.sincpro_logger import logger

FAILURES = {
    sqlite3.SQLITE_FULL: FailureCode.DISK_IS_FULL,
    sqlite3.SQLITE_CORRUPT: FailureCode.DATA_IS_DAMAGED,
    sqlite3.SQLITE_NOTADB: FailureCode.DATA_IS_DAMAGED,
}
"""What SQLite's own codes mean for a person."""


def _causes(error: BaseException) -> Iterator[BaseException]:
    """The error and what caused it, down to the first one."""
    cause: BaseException | None = error
    while cause is not None:
        yield cause
        cause = cause.__cause__ or cause.__context__


def failure_code_of(error: BaseException, otherwise: FailureCode) -> FailureCode:
    """What an error of the database is for a person, whoever wrapped it: a full disk and a damaged
    file are not a migration that fails."""
    for cause in _causes(error):
        if isinstance(cause, OSError) and cause.errno == errno.ENOSPC:
            return FailureCode.DISK_IS_FULL
        if isinstance(cause, sqlite3.Error):
            # The first byte is the code; the rest says more about it (SQLITE_CORRUPT_INDEX).
            primary = getattr(cause, "sqlite_errorcode", 0) & 0xFF
            if primary in FAILURES:
                return FAILURES[primary]
    return otherwise


def _open(database: Path, timeout: float = 5.0) -> closing[sqlite3.Connection]:
    """A database for a `with`, whose changes are on the disk for real on macOS too: there SQLite
    asks it only when it is told."""
    opened = sqlite3.connect(database, timeout)
    opened.execute("pragma fullfsync = on")
    return closing(opened)


def _is_empty(database: Path) -> bool:
    """Whether there is nothing in it: no file yet, or a file with no table. One that cannot be read
    is not empty."""
    if not database.stat().st_size:
        return True
    with _open(database) as opened:
        try:
            return opened.execute("select count(*) from sqlite_master").fetchone() == (0,)
        except sqlite3.DatabaseError:
            return False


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
        with _open(database) as origin, _open(part) as destination:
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


class DatabaseCopies:
    """Every database of the data folder, and the folder of their copies."""

    def __init__(self, folders: DesktopFolders) -> None:
        self.folders = folders

    def databases(self) -> list[str]:
        """The file of each database that holds something."""
        found = self.folders.data.glob(f"*{DATABASE}")
        return sorted(database.name for database in found if not _is_empty(database))

    def _copy_all(self, names: Callable[[str], str]) -> dict[str, str]:
        """Every database copied under the name `names` gives to it: each one's file, and its copy."""
        copies = {
            database: names(database.removesuffix(DATABASE)) for database in self.databases()
        }
        for database, copy in copies.items():
            self.folders.copies.mkdir(exist_ok=True)
            copy_database(self.folders.data / database, self.folders.copies / copy)
        return copies

    def make(self, of: str, before: str) -> dict[str, str]:
        """Every database copied as version `of` left it, before another one changes it.

        Its date is after the one of every other copy, for that is how the last ones are told. Context:
        an old computer whose battery ended starts each day on the first one of its clock.
        """
        dates = [copy.stat().st_mtime for copy in self.folders.copies.glob(f"*{DATABASE}")]
        made = self._copy_all(
            lambda database: DatabaseCopy(database=database, of=of, before=before).file
        )
        moment = max([time.time(), *(date + 1 for date in dates)])
        for copy in made.values():
            os.utime(self.folders.copies / copy, (moment, moment))
        return made

    def set_aside(self, of: str) -> dict[str, str]:
        """Every database copied under a name nothing ever deletes: what a later version wrote, on
        the day a person goes back to an earlier one."""
        moment = f"{datetime.now():%Y%m%dT%H%M%S%f}"
        return self._copy_all(
            lambda database: f"{database}_of_{of}_set_aside_{moment}{DATABASE}"
        )

    def _empty(self, database: str) -> None:
        with (
            closing(sqlite3.connect(":memory:")) as nothing,
            _open(self.folders.data / database) as destination,
        ):
            nothing.backup(destination)

    def put_back(self, copies: Mapping[str, str], of: str) -> None:
        """The databases as those copies have them, in place.

        1. What is there is copied first, as the unfinished data of version `of`, over the last one
           of that name: somebody may have put a good file there by hand. When that cannot be
           done, the copies are worth more.
        2. A database that was not there when the copies were made is left empty: the next attempt
           starts as that one did.
        3. Every other one is its copy again.
        Final: one whose copy somebody deleted stays as it is, for there is nothing better.
        """
        try:
            self._copy_all(lambda database: f"{database}_of_{of}_unfinished{DATABASE}")
        except (sqlite3.Error, OSError) as error:
            logger.warning(f"the unfinished data of {of} was not copied: {error}")
        for database in self.databases():
            if database not in copies:
                self._empty(database)
        for database, copy in copies.items():
            if not (self.folders.copies / copy).exists():
                logger.warning(f"{copy} is not there: {database} stays as it is")
                continue
            with (
                _open(self.folders.copies / copy) as origin,
                _open(self.folders.data / database) as destination,
            ):
                origin.backup(destination)

    def _made(self) -> dict[tuple[str, str], list[DatabaseCopy]]:
        """The copies there are, by the versions they are between, from the last one made to the
        first."""
        if not self.folders.copies.exists():
            return {}
        by_age = sorted(
            self.folders.copies.glob(f"*{DATABASE}"),
            key=lambda file: (file.stat().st_mtime_ns, file.name),
            reverse=True,
        )
        made: dict[tuple[str, str], list[DatabaseCopy]] = {}
        for file in by_age:
            copy = DatabaseCopy.read(file.name)
            if copy is not None:
                made.setdefault((copy.of, copy.before), []).append(copy)
        return made

    def known_by(self, version: str) -> list[DatabaseCopy]:
        """The copies program `version` can open: those of the latest version that is not after it,
        the last ones made. None when every copy is of a later one."""
        opens = [
            copies
            for (of, _), copies in self._made().items()
            if of != UNKNOWN and ProgramVersion.read(of) <= ProgramVersion.read(version)
        ]
        # `max` answers the first of those that are equal, and the last one made is the first.
        return max(opens, key=lambda copies: ProgramVersion.read(copies[0].of), default=[])

    def remove_old(self, retained: int) -> None:
        """Only the last `retained` copies are left; what was set aside is no copy, and stays. One
        that somebody has open is left for the next update."""
        for copies in list(self._made().values())[retained:]:
            for copy in copies:
                try:
                    (self.folders.copies / copy.file).unlink()
                except OSError as error:
                    logger.warning(f"the old copy {copy.file} was not deleted: {error}")

    def write_ahead(self) -> None:
        """Every database in the mode in which a report is read while a sale is written. It is a
        property of the file: once is enough."""
        for database in self.databases():
            with _open(self.folders.data / database) as opened:
                opened.execute("pragma journal_mode = wal")

    def gather(self) -> None:
        """Everything that was saved in the file of its database, and nothing only in the log beside
        it: a person who copies that one file by hand has the sales of today."""
        for database in self.databases():
            with _open(self.folders.data / database, timeout=1) as opened:
                opened.execute("pragma wal_checkpoint(truncate)")
