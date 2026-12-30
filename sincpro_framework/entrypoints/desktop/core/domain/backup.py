"""One backup: everything the customer saved, in one file that goes to another disk."""

import re
from datetime import datetime
from pathlib import Path
from typing import Self

from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject

FORM = re.compile(
    r"^(?P<identifier>\S+) (?P<version>\S+) (?P<machine>\S+) (?P<moment>\d{4}-\d\d-\d\d \d{6})\.zip$"
)
MOMENT = "%Y-%m-%d %H%M%S"


class BackupFacts(ImmutableDataTransferObject):
    """What a backup is. It is inside of each one too, whatever its file is called."""

    identifier: str
    """The program it is of."""
    version: str
    """The version that made it: this one opens it, or a later one."""
    machine: str
    """The installation that made it, for several write in one folder."""
    moment: datetime
    """How the data was then."""

    @property
    def file_name(self) -> str:
        """`com.example.shop 4.0.0 TILL-1-7f3a 2026-12-30 081502.zip`, on the clock of that machine."""
        moment = self.moment.strftime(MOMENT)
        return f"{self.identifier} {self.version} {self.machine} {moment}.zip"


class DesktopBackup(BackupFacts):
    """A backup, and the file it is in."""

    file: Path
    size: int
    """In bytes."""

    @classmethod
    def read(cls, file: Path) -> Self | None:
        """What the name of a file says; `None` when it is not the one of a backup.

        Context: none is opened to know which there are. They may be in a folder that is on the
        internet, and each one would be downloaded.
        """
        found = FORM.match(file.name)
        if found is None:
            return None
        try:
            moment = datetime.strptime(found["moment"], MOMENT).astimezone()
        except ValueError:  # the month 13: a person wrote that name
            return None
        return cls.model_validate(
            {**found.groupdict(), "moment": moment, "file": file, "size": file.stat().st_size}
        )
