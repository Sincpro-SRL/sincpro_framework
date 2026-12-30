"""The two files the program writes about itself in the data folder: what it remembers, and the
update that has not finished."""

from pydantic import ValidationError

from sincpro_framework.desktop.domain.database_copy import UnfinishedUpdate
from sincpro_framework.desktop.domain.folders import DesktopFolders
from sincpro_framework.desktop.domain.installation import InstallationMemory
from sincpro_framework.desktop.infrastructure.whole_files import (
    once_nobody_has_it,
    write_whole,
)


class InstallationRecords:
    """`installation.json` and `updating.json` of one installation."""

    def __init__(self, folders: DesktopFolders) -> None:
        self._memory = folders.data / "installation.json"
        self._update = folders.data / "updating.json"

    def memory(self) -> InstallationMemory:
        """What the last start left; nothing when there was none, or somebody broke the file: it
        only holds what the program can find out again."""
        try:
            return InstallationMemory.model_validate_json(self._memory.read_bytes())
        except (FileNotFoundError, ValidationError):
            return InstallationMemory()

    def remember(self, port: int | None = None, version: str | None = None) -> None:
        """Write what is given over what was remembered."""
        given = {
            name: value
            for name, value in {"port": port, "version": version}.items()
            if value is not None
        }
        remembered = self.memory()
        written = remembered.model_copy(update=given)
        if written != remembered:
            write_whole(self._memory, written.model_dump_json(indent=2))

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
