"""What a program is on every machine, what is where on this one, and what it remembers."""

from pathlib import Path

from sincpro_framework.entrypoints.desktop.core.domain.backup import BackupFacts
from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject

MANIFEST = "desktop.build.yml"
"""The file of a project that says which program it is."""


class ProgramFacts(ImmutableDataTransferObject):
    """What a program is, the same wherever it is installed: `build` writes it beside the packed
    backend, `run` reads it from the manifest."""

    name: str
    identifier: str
    """Names its data folder: it never changes."""
    version: str
    backend: str
    """`module:name` of its `DesktopApplication`."""
    programs: tuple[str, ...] = ()
    """The programs in other languages it brings."""


class InstalledProgram(ImmutableDataTransferObject):
    """A program in another language, on this machine."""

    name: str
    path: Path
    address: str
    """Where it answers when it is one of those always on: `http://127.0.0.1:51234`."""
    key: str
    """What it has to ask for: a page of the person's browser can reach the address too."""

    @property
    def port(self) -> int:
        """The port of its address."""
        return int(self.address.rpartition(":")[2])


class Installation(ImmutableDataTransferObject):
    """One start of a program: what it is, and where everything of this machine is."""

    facts: ProgramFacts
    data_folder: Path
    screens: Path | str | None = None
    """The folder of the built screens, or the address of the server that serves them while they
    are being developed; none when they were not built."""
    template: Path | None = None
    """The project's own sections of `desktop.yml`, for the day it is created."""
    programs: tuple[InstalledProgram, ...] = ()
    key: str | None = None
    """What the API asks for; nobody asks for anything without it."""
    use_copy: bool = False
    restore: Path | None = None
    """The backup to open instead of the data there is."""
    port: int | None = None
    """The port the API has to answer on; the one it remembers, when nobody says."""


class InstallationMemory(ImmutableDataTransferObject):
    """What an installation remembers from one start to the next."""

    port: int | None = None
    """Where the API answered: a browser stores saved views and preferences per address, so with
    another port each day they would be lost."""
    version: str | None = None
    """The last version of the program that opened this data."""
    machine: str | None = None
    """How its backups are told from the ones of another installation."""
    backup_folder: Path | None = None
    """Where a person said their backups go."""
    last_backup: BackupFacts | None = None
    """The last one made there."""
