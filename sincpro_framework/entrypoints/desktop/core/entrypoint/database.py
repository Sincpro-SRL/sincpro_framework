"""The database of a project, on the customer's machine.

database = DesktopDatabase("main.sqlite3")
"""

from typing import Any

from sincpro_framework.data_layer.orm import Database
from sincpro_framework.entrypoints.desktop.core.entrypoint.installation import desktop_folders
from sincpro_framework.entrypoints.desktop.core.infrastructure.sqlite_engine import (
    store_for_a_customer,
)


class DesktopDatabase(Database):
    """A `Database` in the data folder of this installation, with what a server does by itself and
    one file on a customer's machine has to be asked for.

        database = DesktopDatabase("main.sqlite3")
        database = DesktopDatabase("main.sqlite3", enforce_foreign_keys=True)

    - What was sold is on the disk when the screen says so, whatever the power does next.
    - A moment is read with its zone, as from PostgreSQL: the screens show the hour of the sale.
    """

    def __init__(self, name: str, **options: Any) -> None:
        """`name` ends in `.sqlite3` and has no folder: it is copied before an update. `options` are
        the ones of `Database`."""
        super().__init__(
            f"sqlite:///{desktop_folders().database(name).as_posix()}", **options
        )
        store_for_a_customer(self.engine)
