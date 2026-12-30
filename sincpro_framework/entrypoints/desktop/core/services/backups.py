"""The backups of an installation: everything the customer saved, on another disk.

    backups = desktop_backups()
    backups.use_folder(Path("E:/"))       another disk, or a folder that some program takes to the internet
    backups.make()                        now; while the program is open there is one every few hours
    backups.made()                        ->  [DesktopBackup(file=E:/…/2026-12-30 081502.zip, …), …]
    backups.restore(file)                 the program opens with it the next time

Context: the copies of an update are beside the data, for the day an update fails. A backup is for the
day the computer does.
"""

import platform
import re
import secrets
import sqlite3
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event, Lock

from sincpro_framework.entrypoints.desktop.core.adapters.backup_files import (
    StagedBackup,
    backups_in,
    facts_in,
    remove_half_written,
    write_backup,
)
from sincpro_framework.entrypoints.desktop.core.adapters.database_copies import (
    failure_code_of,
)
from sincpro_framework.entrypoints.desktop.core.adapters.installation_records import (
    InstallationRecords,
)
from sincpro_framework.entrypoints.desktop.core.domain import exceptions
from sincpro_framework.entrypoints.desktop.core.domain.backup import (
    BackupFacts,
    DesktopBackup,
)
from sincpro_framework.entrypoints.desktop.core.domain.contract import (
    BackupAtHand,
    FailureCode,
)
from sincpro_framework.entrypoints.desktop.core.domain.folders import DesktopFolders
from sincpro_framework.entrypoints.desktop.core.domain.version import ProgramVersion
from sincpro_framework.sincpro_logger import logger

MAKING = Lock()
"""One at a time: each copies its databases in the same place."""


def _refusal(what: str, error: Exception) -> exceptions.BackupRefused:
    """An error of a disk, for the person who can do something about it."""
    if failure_code_of(error, FailureCode.COULD_NOT_START) == FailureCode.DISK_IS_FULL:
        return exceptions.BackupWithoutRoom(f"{what}: there is no room for it on the disk")
    return exceptions.BackupRefused(f"{what}: {error}")


class DesktopBackups:
    """The backups of one installation."""

    def __init__(
        self, folders: DesktopFolders, identifier: str, version: str, retained: int = 30
    ) -> None:
        """Of the program `identifier`, in its `version`. The last `retained` backups stay."""
        self.folders = folders
        self.identifier = identifier
        self.version = version
        self.retained = retained
        self.records: InstallationRecords = InstallationRecords(folders)
        self.staged: StagedBackup = StagedBackup(folders)

    @property
    def folder(self) -> Path | None:
        """Where they go; `None` until a person says it, and none is made."""
        return self.records.memory().backup_folder

    @property
    def last(self) -> BackupFacts | None:
        """The last one made in that folder. It is known also while its disk is not connected."""
        return self.records.memory().last_backup

    def use_folder(self, folder: Path | None) -> None:
        """They go to `folder` from now on; with `None` no more are made. Those there are stay.

        Refused when it is not there, nothing can be written in it, or it is of the data itself,
        which would be lost with it.
        """
        if folder is not None:
            folder = folder.absolute()
            if not folder.is_dir():
                raise exceptions.BackupFolderMissing(
                    f"{folder} is not there: is its disk connected?"
                )
            if folder.resolve().is_relative_to(self.folders.data.resolve()):
                raise exceptions.BackupRefused(
                    f"{folder} is where the data itself is: both would be lost together"
                )
            try:
                tempfile.TemporaryFile(dir=folder).close()
            except OSError as error:
                raise _refusal(f"nothing can be written in {folder}", error) from error
        self.records.use_backup_folder(folder)

    def _machine(self) -> str:
        """The name of this installation in its backups: the one of the computer, which a person
        knows, and four letters.

        Context: two computers may have the same name. So does one that was installed again, and
        what it made before is all that is left of its data.
        """
        machine = self.records.memory().machine
        if machine is None:
            computer = re.sub(r"[^A-Za-z0-9-]+", "-", platform.node().partition(".")[0])
            machine = f"{computer.strip('-') or 'computer'}-{secrets.token_hex(2)}"
            self.records.remember(machine=machine)
        return machine

    def _remove_old(self, made: DesktopBackup) -> None:
        """Only the last ones of this installation are left, and the one just made is always one of
        them: a clock may say it is of years ago."""
        before = [
            backup
            for backup in backups_in(made.file.parent, self.identifier)
            if backup.machine == made.machine and backup.file != made.file
        ]
        for backup in before[self.retained - 1 :]:
            backup.file.unlink(missing_ok=True)

    def make(self) -> DesktopBackup:
        """Everything the customer saved until now, in a new file of the folder.

        1. Refused when nobody chose the folder, or its disk is not connected.
        2. Written while the program is used. A database that is damaged is refused: a bad backup
           takes the place of no good one.
        3. Remembered as the last one.
        Final: those that are too old are removed. One that cannot be is left for the next time.
        """
        folder = self.folder
        if folder is None:
            raise exceptions.BackupFolderMissing("nobody chose the folder of the backups")
        with MAKING:
            if not folder.is_dir():
                raise exceptions.BackupFolderMissing(
                    f"{folder} is not there: is its disk connected?"
                )
            facts = BackupFacts(
                identifier=self.identifier,
                version=self.version,
                machine=self._machine(),
                moment=datetime.now().astimezone().replace(microsecond=0),
            )
            try:
                remove_half_written(folder, facts)
                made = write_backup(self.folders, folder, facts)
            except (OSError, sqlite3.Error) as error:
                raise _refusal("the backup was not made", error) from error
            self.records.remember(last_backup=facts)
            try:
                self._remove_old(made)
            except OSError as error:
                logger.warning(f"an old backup was not removed: {error}")
        logger.info(f"the backup {made.file} was made")
        return made

    def made(self) -> list[DesktopBackup]:
        """The backups of this program that are in the folder, whichever machine made them, the last
        one first; none while its disk is not connected."""
        folder = self.folder
        return backups_in(folder, self.identifier) if folder is not None else []

    def at_hand(self) -> BackupAtHand | None:
        """The last one this installation made, when its file is there: another machine may write in
        the same folder, and its data is not this one's."""
        folder, last = self.folder, self.last
        if folder is None or last is None or not (folder / last.file_name).exists():
            return None
        return BackupAtHand(file=folder / last.file_name, moment=last.moment)

    def restore(self, file: Path) -> None:
        """Open with this backup from the next start on; until then nothing changes.

        1. Refused when it is not a backup of this program, or a later version made it.
        2. Everything it has, taken out beside the data, so its disk can leave.
        Final: the next start puts it in the place of the data, which stays in `copies/`.
        """
        facts = facts_in(file)
        if facts.identifier != self.identifier:
            raise exceptions.NotABackup(f"{file} is a backup of another program")
        if ProgramVersion.read(facts.version) > ProgramVersion.read(self.version):
            raise exceptions.BackupIsNewer(
                f"{file} was made by version {facts.version}, which this one does not know: "
                f"it is {self.version}"
            )
        try:
            self.staged.take_out(file)
        except OSError as error:
            raise _refusal("the backup was not restored", error) from error

    def put_in_place(self) -> None:
        """The backup somebody asked to restore, as the data: a start does it before anything reads
        the data.

        1. What there is, moved to `copies/`, where nothing deletes it.
        2. What the backup has, in its place.
        3. Its version is the last one that opened the data: the steps from there are still to run.
        Final: nothing is waiting any more.
        """
        self.staged.set_data_aside()
        facts = self.staged.take_its_place()
        if facts is not None:
            self.records.remember(version=facts.version)
            logger.info(f"the backup {facts.file_name} is the data now")
        self.staged.finish()


class RegularBackups:
    """A backup every few hours, while the program is open."""

    def __init__(
        self,
        backups: DesktopBackups,
        every: timedelta,
        between_looks: timedelta = timedelta(minutes=1),
    ) -> None:
        self.backups = backups
        self.every = every
        self.between_looks = between_looks
        self._stopped = Event()
        self._said = ""

    def _is_due(self) -> bool:
        """Whether the last one is of long ago.

        Context: a computer whose battery ended goes back to the same day each morning, and one
        whose clock was corrected has a backup of the future: of those nothing can be told.
        """
        if self.backups.folder is None:
            return False
        last = self.backups.last
        if last is None:
            return True
        return not timedelta(0) <= datetime.now().astimezone() - last.moment < self.every

    def make_if_due(self) -> None:
        """Make it when it is time. One that fails is tried again at the next look, and the log says
        it when the reason is another one."""
        if not self._is_due():
            return
        try:
            self.backups.make()
            self._said = ""
        except Exception as error:
            if str(error) != self._said:
                self._said = str(error)
                logger.warning(f"no backup, and it is tried again: {error}")

    def run(self) -> None:
        """Look until `stop`. The first time is not at once: an old computer has enough with opening
        the program."""
        while not self._stopped.wait(self.between_looks.total_seconds()):
            self.make_if_due()

    def stop(self) -> None:
        """No more; the one being written ends first."""
        self._stopped.set()
