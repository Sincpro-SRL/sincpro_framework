"""What a desktop program refuses, each with what to do about it."""

from sincpro_framework.entrypoints.desktop.core.domain.contract import Failed
from sincpro_framework.exceptions import (
    ClientError,
    FailureKind,
    FrameworkError,
    ProgrammingError,
)


class InvalidVersion(ProgrammingError):
    """A version written as no installer reads it."""


class UnknownInstallation(ProgrammingError):
    """Something asked where this program stores its data, and nobody said."""


class UnknownProgram(ProgrammingError):
    """A program in another language that the manifest does not declare."""


class BackupRefused(ClientError):
    """A backup that was not made, or not restored. Nothing of the person changed, and the message
    says to them why."""

    failure_kind = FailureKind.DOMAIN


class BackupFolderMissing(BackupRefused):
    """The folder of the backups is not there: nobody chose one, or its disk is not connected."""


class BackupWithoutRoom(BackupRefused):
    """There is no room for it on a disk."""


class NotABackup(BackupRefused):
    """The file is not a backup of this program, or it is not whole."""


class BackupIsNewer(BackupRefused):
    """A later version of the program wrote that data: this one does not know it."""


class StartRefused(FrameworkError):
    """The backend does not start; `failed` is what it tells the runtime."""

    def __init__(self, failed: Failed) -> None:
        """What happened, as the contract says it."""
        super().__init__(f"{failed.code}: {failed.message}")
        self.failed: Failed = failed
