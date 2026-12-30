"""What the runtime and the backend say to each other: one JSON per line, on the standard streams.

    runtime  →  {"contract": 1, "key": "…", "program_folder": "…", "data_folder": "…"}
    backend  →  {"state": "preparing", "step": "add currency", "number": 2, "of": 3}
    backend  →  {"state": "ready", "port": 57195, "version": "4.0.0", …}
    backend  →  {"state": "failed", "code": "migration_failed", "trace_id": "4bf9…", …}

The input that closes is the runtime asking the backend to end.

Context: both travel in one package, so they always have the same version and nothing is negotiated.
`runtime/tests/contract.json` holds an example of every line. The tests of Python and the ones of
Rust read that file: a side that changes alone fails.
"""

from datetime import datetime
from enum import StrEnum
from pathlib import Path

from sincpro_framework.entrypoints.desktop.core.domain.settings import Channel, DownloadMode
from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject

CONTRACT = 1
"""The number of this contract, in the first line of every process it is spoken with."""


class FailureCode(StrEnum):
    """Why a program did not start — what the runtime's own page explains to a person."""

    CONFIGURATION_INVALID = "configuration_invalid"
    """`desktop.yml` cannot be read, or a value in it cannot be used."""
    MIGRATION_FAILED = "migration_failed"
    """A step failed; the data is back as it was."""
    DATA_IS_NEWER = "data_is_newer"
    """A later version of the program wrote the data: this one does not know it."""
    DATA_IS_DAMAGED = "data_is_damaged"
    """The database cannot be read, or a step left it half-way and there is no copy to put back."""
    DISK_IS_FULL = "disk_is_full"
    """There is no room for the copy an update needs; nothing was touched."""
    BACKUP_REFUSED = "backup_refused"
    """The backup a person asked to restore is not one, or a later version made it. The data is as it
    was."""
    INSTALLATION_UNFINISHED = "installation_unfinished"
    """The installer was cut and the program is not whole. The runtime says it, and starts nothing."""
    COULD_NOT_START = "could_not_start"
    """Anything else: its error is in the log, under its number."""


class Launch(ImmutableDataTransferObject):
    """The one line the backend is started with."""

    contract: int = CONTRACT
    key: str
    """What the API of this start asks for: nobody else on the machine knows it."""
    program_folder: Path
    """Where the program is installed: `web/` and `programs/` are inside."""
    data_folder: Path
    use_copy: bool = False
    """Open the data as it was before a later version changed it: what a person asks for after
    `data_is_newer`."""
    restore: Path | None = None
    """The backup to open instead of the data: what a person asks for after `data_is_damaged`."""


class ProgramLaunch(ImmutableDataTransferObject):
    """The one line an always-on program in another language is started with: as the backend's, and
    the port it has to listen on."""

    contract: int = CONTRACT
    key: str
    port: int
    data_folder: Path


class BackendStatus(StrEnum):
    """How far a start is."""

    PREPARING = "preparing"
    READY = "ready"
    FAILED = "failed"


class Preparing(ImmutableDataTransferObject):
    """It is on its way. While it says so nobody ends it for taking long."""

    state: BackendStatus = BackendStatus.PREPARING
    step: str | None = None
    """What the migration in play is called."""
    number: int | None = None
    of: int | None = None


class Ready(ImmutableDataTransferObject):
    """It answers on `port`, of this machine alone."""

    state: BackendStatus = BackendStatus.READY
    port: int
    version: str
    channel: Channel = Channel.STABLE
    download: DownloadMode = DownloadMode.ASK


class BackupAtHand(ImmutableDataTransferObject):
    """The last backup of this installation, when its disk is connected."""

    file: Path
    moment: datetime


class Failed(ImmutableDataTransferObject):
    """It did not start, and ends after saying it."""

    state: BackendStatus = BackendStatus.FAILED
    code: FailureCode
    message: str = ""
    """What happened, for whoever helps this person: the page shows it small, under its own words."""
    trace_id: str | None = None
    """The number of this error: every line of the log about it has it."""
    restored: str | None = None
    """The copy that was put back."""
    needs: str | None = None
    """The version of the program that opens this data."""
    copy_of: str | None = None
    """The version whose data is in a copy this program can open."""
    backup: BackupAtHand | None = None
    """The one to open when the data cannot be read."""


type BackendState = Preparing | Ready | Failed
"""Any line the backend writes."""
