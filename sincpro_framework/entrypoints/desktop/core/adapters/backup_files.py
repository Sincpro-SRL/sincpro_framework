"""The backups as files: one zip each, with everything the customer saved.

write_backup(folders, Path("E:/"), facts)
    ->  E:/com.example.shop 4.0.0 TILL-1-7f3a 2026-12-30 081502.zip
            backup.json              what it is
            data/desktop.yml         the data folder, but what is of that machine alone
            data/main.sqlite3

Its comment is how many files it has. Python reads a damaged index until where it can, and says
nothing of what comes after: a shop would open without its sales.
"""

import lzma
import shutil
import zipfile
import zlib
from collections.abc import Iterator
from contextlib import suppress
from datetime import datetime
from pathlib import Path

from sincpro_framework.entrypoints.desktop.core.domain import exceptions
from sincpro_framework.entrypoints.desktop.core.domain.backup import (
    BackupFacts,
    DesktopBackup,
)
from sincpro_framework.entrypoints.desktop.core.domain.folders import DATABASE, DesktopFolders
from sincpro_framework.entrypoints.desktop.core.infrastructure.sqlite_files import (
    copy_database,
)
from sincpro_framework.entrypoints.desktop.core.infrastructure.whole_files import (
    on_the_disk,
    once_nobody_has_it,
)

FACTS, DATA, PART = "backup.json", "data", ".part"
WAITS, TAKES_ITS_PLACE = "restoring_", "restored_"
OF_THE_MACHINE = frozenset(
    {"installation.json", "windows.json", "copies", "packages", "browser", "logs"}
)
"""What another machine has of its own, or makes again."""
OF_AN_OPEN_PROGRAM = (f"{DATABASE}-wal", f"{DATABASE}-shm", "updating.json")
"""How what is there only while a database is open, or an update has not finished, ends."""
NOT_WHOLE = (
    zipfile.BadZipFile,
    zlib.error,
    lzma.LZMAError,
    EOFError,
    RuntimeError,
    ValueError,
)
"""What Python says of a zip that is not as it was written, or that asks for a password."""


def _of_the_customer(data: Path) -> Iterator[Path]:
    """What is of the customer in the first level of their data folder: the settings, the databases
    and the files of the project."""
    for entry in sorted(data.iterdir()):
        is_of_a_restore = entry.name.startswith((WAITS, TAKES_ITS_PLACE))
        is_half_written = entry.name.endswith(PART)
        if not (entry.name in OF_THE_MACHINE or is_of_a_restore or is_half_written):
            yield entry


def write_backup(folders: DesktopFolders, folder: Path, facts: BackupFacts) -> DesktopBackup:
    """Write one in `folder` while the program is used.

    1. Each database, copied whole and apart: what is saved meanwhile is in the next backup.
    2. Those copies and every other file, in a zip under another name.
    Final: it is on that disk for real, and takes its name: one that has it is whole.
    """
    file = folder / facts.file_name
    part, copy = file.with_name(f"{file.name}{PART}"), folders.data / f"backup{PART}"
    try:
        # A computer whose battery ended has files of before 1980, which a zip does not know.
        with zipfile.ZipFile(
            part, "w", zipfile.ZIP_DEFLATED, compresslevel=1, strict_timestamps=False
        ) as backup:
            backup.writestr(FACTS, facts.model_dump_json(indent=2))
            for entry in _of_the_customer(folders.data):
                if entry.name.endswith(OF_AN_OPEN_PROGRAM):
                    continue
                if entry.name.endswith(DATABASE):
                    copy_database(entry, copy)
                    backup.write(copy, f"{DATA}/{entry.name}")
                    continue
                for path in (entry, *entry.rglob("*")):
                    with suppress(FileNotFoundError):  # the project removed it meanwhile
                        backup.write(
                            path, f"{DATA}/{path.relative_to(folders.data).as_posix()}"
                        )
            backup.comment = str(len(backup.namelist())).encode()
        on_the_disk(part)
        once_nobody_has_it(lambda: part.replace(file))
    finally:
        copy.unlink(missing_ok=True)
        part.unlink(missing_ok=True)
    return DesktopBackup(**facts.model_dump(), file=file, size=file.stat().st_size)


def backups_in(folder: Path, identifier: str) -> list[DesktopBackup]:
    """The backups of a program in `folder`, the last one first; none when the folder is not there."""
    found = [DesktopBackup.read(file) for file in folder.glob(f"{identifier} *.zip")]
    backups = [backup for backup in found if backup is not None]
    return sorted(backups, key=lambda backup: backup.moment, reverse=True)


def remove_half_written(folder: Path, facts: BackupFacts) -> None:
    """What a cut left of the ones this installation was writing in `folder`."""
    for part in folder.glob(f"{facts.identifier} * {facts.machine} *.zip{PART}"):
        part.unlink(missing_ok=True)


def facts_in(file: Path) -> BackupFacts:
    """What a file says it is; refused when it is no backup, or some of its files are missing."""
    try:
        with zipfile.ZipFile(file) as backup:
            facts = BackupFacts.model_validate_json(backup.read(FACTS))
            if backup.comment != str(len(backup.namelist())).encode():
                raise zipfile.BadZipFile("some of its files are missing")
            return facts
    except (OSError, KeyError, *NOT_WHOLE) as error:
        raise exceptions.NotABackup(f"{file} is not a backup: {error}") from error


class StagedBackup:
    """A backup taken out beside the data, until a start puts it in its place.

        restoring_20261230T081502/     whole, it waits for a start
        restored_20261230T081502/      what there was is in `copies/`, and this is taking its place

    Context: every step is one change of name, which is done or is not. A start that was cut goes on
    where it was.
    """

    def __init__(self, folders: DesktopFolders) -> None:
        self.folders = folders

    def _named(self, start: str) -> list[Path]:
        """Those whose name starts so, from the first one taken out to the last."""
        found = self.folders.data.glob(f"{start}*")
        return sorted(folder for folder in found if folder.suffix != PART)

    def _discard(self, folder: Path) -> None:
        """Remove one; a cut never leaves half of it with the name of a whole one."""
        part = folder.with_name(f"{folder.name}{PART}")
        once_nobody_has_it(lambda: folder.rename(part))
        shutil.rmtree(part, ignore_errors=True)

    def take_out(self, file: Path) -> None:
        """Everything of a backup, beside the data.

        1. Under a name no start looks at. The zip says when a file is not as it was written.
        2. Each one on the disk for real.
        Final: it takes its name, instead of another one that was waiting.
        """
        waiting = self.folders.data / f"{WAITS}{datetime.now():%Y%m%dT%H%M%S%f}"
        part = waiting.with_name(f"{waiting.name}{PART}")
        try:
            (part / DATA).mkdir(parents=True)  # a backup of nothing has no folder in it
            with zipfile.ZipFile(file) as backup:
                backup.extractall(part)
            on_the_disk(part, *part.rglob("*"))
            for other in self._named(WAITS):
                self._discard(other)
            once_nobody_has_it(lambda: part.rename(waiting))
        except NOT_WHOLE as error:
            raise exceptions.NotABackup(f"{file} is not whole: {error}") from error
        finally:
            shutil.rmtree(part, ignore_errors=True)

    def set_data_aside(self) -> None:
        """What there is, in `copies/`, when a backup waits: nothing of before is left when it stops
        waiting."""
        for waiting in self._named(WAITS):
            moment = waiting.name.removeprefix(WAITS)
            aside = self.folders.copies / f"replaced_{moment}"
            aside.mkdir(parents=True, exist_ok=True)
            for entry in _of_the_customer(self.folders.data):
                once_nobody_has_it(lambda: entry.rename(aside / entry.name))
            taking = self.folders.data / f"{TAKES_ITS_PLACE}{moment}"
            once_nobody_has_it(lambda: waiting.rename(taking))

    def take_its_place(self) -> BackupFacts | None:
        """What it has, as the data; what it is, or `None` when there is none."""
        for taking in self._named(TAKES_ITS_PLACE):
            for entry in (taking / DATA).iterdir():
                once_nobody_has_it(lambda: entry.rename(self.folders.data / entry.name))
            return BackupFacts.model_validate_json((taking / FACTS).read_bytes())
        return None

    def finish(self) -> None:
        """Nothing of it is left, nor of one that was cut while it was taken out."""
        for taking in self._named(TAKES_ITS_PLACE):
            self._discard(taking)
        for part in self.folders.data.glob(f"rest*_*{PART}"):
            shutil.rmtree(part, ignore_errors=True)
