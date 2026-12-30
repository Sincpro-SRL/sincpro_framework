"""What a desktop program refuses, each with what to do about it."""

from sincpro_framework.desktop.domain.contract import Failed
from sincpro_framework.exceptions import FrameworkError, ProgrammingError


class InvalidVersion(ProgrammingError):
    """A version written as no installer reads it."""


class UnknownInstallation(ProgrammingError):
    """Something asked where this program stores its data, and nobody said."""


class UnknownProgram(ProgrammingError):
    """A program in another language that the manifest does not declare."""


class StartRefused(FrameworkError):
    """The backend does not start; `failed` is what it tells the runtime."""

    def __init__(self, failed: Failed) -> None:
        """What happened, as the contract says it."""
        super().__init__(f"{failed.code}: {failed.message}")
        self.failed: Failed = failed
