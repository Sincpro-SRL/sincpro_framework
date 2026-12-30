"""The two files the program writes about itself in the data folder: what it remembers, and the
update that has not finished."""

from pathlib import Path
from threading import Lock

from pydantic import ValidationError

from sincpro_framework.entrypoints.desktop.core.domain.backup import BackupFacts
from sincpro_framework.entrypoints.desktop.core.domain.database_copy import UnfinishedUpdate
from sincpro_framework.entrypoints.desktop.core.domain.folders import DesktopFolders
from sincpro_framework.entrypoints.desktop.core.domain.installation import InstallationMemory
from sincpro_framework.entrypoints.desktop.core.infrastructure.whole_files import (
    once_nobody_has_it,
    write_whole,
)
from sincpro_framework.sincpro_logger import logger

WRITING = Lock()
"""One at a time: it is read whole and written whole, and a backup ends on a thread of its own."""


class InstallationRecords:
    """`installation.json` and `updating.json` of one installation."""

    def __init__(self, folders: DesktopFolders) -> None:
        self._memory = folders.data / "installation.json"
        self._update = folders.data / "updating.json"

    def memory(self) -> InstallationMemory:
        """What the last start left; nothing when there was none, or somebody broke the file: the
        program opens the same, and a person chooses the folder of the backups again."""
        try:
            return InstallationMemory.model_validate_json(self._memory.read_bytes())
        except FileNotFoundError:
            return InstallationMemory()
        except ValidationError as error:
            logger.warning(f"{self._memory} cannot be read, and starts again: {error}")
            return InstallationMemory()

    def _write(self, changes: dict[str, object]) -> None:
        with WRITING:
            remembered = self.memory()
            written = remembered.model_copy(update=changes)
            if written != remembered:
                write_whole(self._memory, written.model_dump_json(indent=2))

    def remember(
        self,
        port: int | None = None,
        version: str | None = None,
        machine: str | None = None,
        last_backup: BackupFacts | None = None,
    ) -> None:
        """Write what is given over what was remembered."""
        given = {
            "port": port,
            "version": version,
            "machine": machine,
            "last_backup": last_backup,
        }
        self._write({name: value for name, value in given.items() if value is not None})

    def use_backup_folder(self, folder: Path | None) -> None:
        """The backups go to `folder` from now on, where none was made yet; `None` makes no more."""
        self._write({"backup_folder": folder, "last_backup": None})

    def unfinished_update(self) -> UnfinishedUpdate | None:
        """The update that was cut, `None` when the last one finished."""
        try:
            return UnfinishedUpdate.model_validate_json(self._update.read_bytes())
        except FileNotFoundError:
            return None

    def update_starts(self, update: UnfinishedUpdate) -> None:
        """From here on a start puts these copies back, until `update_finished`."""
        write_whole(self._update, update.model_dump_json(indent=2))

    def update_finished(self) -> None:
        """The data is ready, or back as it was."""
        once_nobody_has_it(lambda: self._update.unlink(missing_ok=True))
