"""One copy of one database, and the update that has not finished."""

import re
from typing import Self

from sincpro_framework.entrypoints.desktop.core.domain.folders import DATABASE
from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject

FORM = re.compile(
    rf"^(?P<database>.+)_of_(?P<of>[^_]+)_before_(?P<before>[^_]+){re.escape(DATABASE)}$"
)
UNKNOWN = "unknown"
"""Written as the origin of a copy when no version had said it opened the data."""


class DatabaseCopy(ImmutableDataTransferObject):
    """A database as version `of` left it, copied before version `before` changed it.

        DatabaseCopy(database="main", of="3.5.0", before="4.0.0").file
            ->  "main_of_3.5.0_before_4.0.0.sqlite3"

    Context: its name says everything, so it cannot disagree with a list written somewhere else, and
    who looks at the folder understands it.
    """

    database: str
    of: str = UNKNOWN
    before: str

    @classmethod
    def read(cls, file: str) -> Self | None:
        """What the name of a file says, `None` when it is not the name of a copy."""
        found = FORM.match(file)
        return cls.model_validate(found.groupdict()) if found else None

    @property
    def file(self) -> str:
        """The name of its file, inside the folder of the copies."""
        return f"{self.database}_of_{self.of}_before_{self.before}{DATABASE}"


class UnfinishedUpdate(ImmutableDataTransferObject):
    """`updating.json`: written once the copies are whole and removed when the data is ready, so a
    start that finds it knows the last one did not finish.

    Context: the position of the migrations is not enough. A cut between two steps leaves a clean
    database half-way, and the next attempt would copy that one over the good copy.
    """

    version: str
    """The program that was opening the data."""
    of: str = UNKNOWN
    """The version that had left the data as the copies have it."""
    copies: dict[str, str]
    """Each database's file, and the copy that puts it back."""
