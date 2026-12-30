"""Where one installation keeps what is the customer's, apart from the program."""

from pathlib import Path

from sincpro_framework.desktop.domain import exceptions
from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject

DATABASE = ".sqlite3"
"""How the name of a database ends: every file of the data folder that ends so is copied before an
update."""


class DesktopFolders(ImmutableDataTransferObject):
    """The data folder of this installation, and what is where inside.

        desktop.yml            the customer's settings
        main.sqlite3           a database of the project
        installation.json      what the program remembers: its port, the version that opened the data
        updating.json          only while an update has not finished
        copies/                the databases as they were before the last updates
        packages/              the programs the runtime can install with no network
        browser/               what the screens store by themselves
        logs/                  what happened, to read or to send in a report

    Context: updating replaces the program whole, so nothing of the customer lives beside it.
    """

    data: Path

    @property
    def settings(self) -> Path:
        """`desktop.yml`: the person's settings, the project's and the framework's."""
        return self.data / "desktop.yml"

    @property
    def copies(self) -> Path:
        """The databases as they were before the last updates."""
        return self.data / "copies"

    @property
    def logs(self) -> Path:
        """What happened, in files that never pass a size."""
        return self.data / "logs"

    def database(self, name: str) -> str:
        """The address `Database` opens for a database of the project.

            Database(desktop_folders().database("main.sqlite3"))

        A name that ends any other way is refused: it would not be copied before an update.
        """
        if not name.endswith(DATABASE):
            raise exceptions.ProgrammingError(
                f"the database {name!r} would not be copied before an update: its name has to "
                f"end in {DATABASE}"
            )
        return f"sqlite:///{(self.data / name).as_posix()}"
