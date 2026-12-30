"""Where the customer's own things are on one machine, apart from the program."""

from pathlib import Path

from sincpro_framework.entrypoints.desktop.core.domain import exceptions
from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject

DATABASE = ".sqlite3"
"""How the name of a database ends: every file of the data folder that ends so is copied before an
update."""


class DesktopFolders(ImmutableDataTransferObject):
    """The data folder of this installation, and what is where inside.

        desktop.yml            the customer's settings
        main.sqlite3           a database of the project
        files/                 its photos and its documents
        installation.json      what the program remembers: its port, the version that opened the data
        windows.json           where the person left each window
        updating.json          only while an update has not finished
        restoring_…/           only while a backup waits for the next start, which puts it here
        copies/                the databases as they were before the last updates, and what a backup
                               took the place of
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
    def files(self) -> Path:
        """The photos and the documents of the project: an update never touches them, and a backup
        takes them."""
        return self.data / "files"

    @property
    def copies(self) -> Path:
        """The databases as they were before the last updates."""
        return self.data / "copies"

    @property
    def logs(self) -> Path:
        """What happened, in files that never pass a size."""
        return self.data / "logs"

    def database(self, name: str) -> Path:
        """The file of a database of the project, that `DesktopDatabase(name)` opens.

        A name that ends any other way, or with a folder, is refused: it would not be copied before an
        update.
        """
        if not name.endswith(DATABASE) or Path(name).name != name:
            raise exceptions.ProgrammingError(
                f"the database {name!r} would not be copied before an update: its name has to "
                f"end in {DATABASE}, and its place is the data folder itself"
            )
        return self.data / name
