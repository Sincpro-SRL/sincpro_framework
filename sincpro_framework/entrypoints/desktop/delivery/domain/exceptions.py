"""What a delivery refuses, each with what to do about it."""

from sincpro_framework.exceptions import ExternalServiceError, ProgrammingError


class InvalidProject(ProgrammingError):
    """The folder has no manifest, or what it says cannot be read."""


class DeliveryRefused(ProgrammingError):
    """Something is not ready to reach a customer; the message says each thing in a line."""


class ToolFailed(ExternalServiceError):
    """A tool of the build — npm, PyInstaller, Tauri — ended with an error; the message ends with
    the last lines it wrote."""
