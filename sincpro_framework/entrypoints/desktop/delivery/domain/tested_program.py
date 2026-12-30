"""What the tests of a project open: said to them in the environment by `test`."""

from pathlib import Path

from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject

TESTED_PROGRAM = "SINCPRO_DESKTOP_TESTED_PROGRAM"


class TestedProgram(ImmutableDataTransferObject):
    """The window a test drives, and the packed program it opens."""

    window: Path
    program_folder: Path | None = None
    """With `backend/`, `web/` and `programs/`: the ones the customer gets. None when the window is
    a whole package, with its own inside."""
