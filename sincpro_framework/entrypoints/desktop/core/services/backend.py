"""The backend of a product while it is open: its data, its loops, its programs and its server."""

import sqlite3
from collections.abc import Callable, Sequence
from datetime import timedelta
from threading import Thread
from typing import Any

from sincpro_framework.data_layer.migrations import Migrations
from sincpro_framework.entrypoints import Loop, Process
from sincpro_framework.entrypoints.desktop.core.adapters.installation_records import (
    InstallationRecords,
)
from sincpro_framework.entrypoints.desktop.core.adapters.local_application import (
    LocalApplication,
)
from sincpro_framework.entrypoints.desktop.core.adapters.local_server import LocalServer
from sincpro_framework.entrypoints.desktop.core.adapters.settings_file import SettingsFile
from sincpro_framework.entrypoints.desktop.core.domain import exceptions
from sincpro_framework.entrypoints.desktop.core.domain.contract import Preparing, Ready
from sincpro_framework.entrypoints.desktop.core.domain.folders import DesktopFolders
from sincpro_framework.entrypoints.desktop.core.domain.installation import Installation
from sincpro_framework.entrypoints.desktop.core.infrastructure.child_programs import (
    AlwaysOnProgram,
)
from sincpro_framework.entrypoints.desktop.core.services.backups import (
    DesktopBackups,
    RegularBackups,
)
from sincpro_framework.entrypoints.desktop.core.services.data_preparation import (
    DataPreparation,
)
from sincpro_framework.sincpro_logger import logger


class Backend:
    """A product on one machine, from its data to its last answer.

    backend = Backend(installation, gateway.app, migrations, loops, ["printer_agent"], 3)
    backend.open(say)     ->  Ready(port=57195, version="4.0.0")
    backend.close()
    """

    def __init__(
        self,
        installation: Installation,
        api: Callable[[], Any],
        migrations: Migrations | None,
        loops: Sequence[Loop],
        programs: Sequence[str],
        retained_copies: int,
    ) -> None:
        """`api` builds the project's ASGI application, once its data is ready. `programs` are the
        names of the ones always on; each has to be of the installation."""
        self.installation = installation
        self.api = api
        self.folders: DesktopFolders = DesktopFolders(data=installation.data_folder)
        self.records: InstallationRecords = InstallationRecords(self.folders)
        self.preparation: DataPreparation = DataPreparation(
            self.folders, migrations, installation.facts.version, retained_copies
        )
        brought = {program.name: program for program in installation.programs}
        unknown = [name for name in programs if name not in brought]
        if unknown:
            raise exceptions.UnknownProgram(
                f"{', '.join(unknown)}: the manifest declares no program with that name; it "
                f"declares {', '.join(brought) or 'none'}"
            )
        always_on = [AlwaysOnProgram(brought[name], self.folders.data) for name in programs]
        self._running: list[Loop] = [*loops, *always_on]
        self._process: Process | None = None
        self._server: LocalServer | None = None

    def open(self, say: Callable[[Preparing], None]) -> Ready:
        """Prepare the data and answer.

        1. The data, taken to this version. Nothing of the project runs before.
        2. The loops, the programs and the backups, each on a thread.
        3. The API built and served, on the port of last time while nobody else has it.
        Final: what the runtime needs to open the screens.
        """
        self.preparation.prepare(say, self.installation.use_copy)
        settings = SettingsFile(self.folders.settings).read()
        facts, wanted = self.installation.facts, settings.backups
        backups = DesktopBackups(
            self.folders, facts.identifier, facts.version, wanted.retained
        )
        regular = RegularBackups(backups, timedelta(hours=wanted.every_hours))
        self._process = Process(*self._running, regular)
        Thread(target=self._process.run, args=(False,), name="loops", daemon=True).start()
        application = LocalApplication(
            self.api(), self.installation.screens, self.installation.key
        )
        remembered = self.records.memory().port
        self._server = LocalServer(application, self.installation.port or remembered)
        self._server.open()
        self.records.remember(port=self._server.port)
        return Ready(
            port=self._server.port,
            version=self.installation.facts.version,
            channel=settings.updates.channel,
            download=settings.updates.download,
        )

    @property
    def first_address(self) -> str:
        """What a browser opens first: it leaves with the key, and shows the screens."""
        assert self._server is not None
        key = self.installation.key
        return f"http://127.0.0.1:{self._server.port}/{f'start/{key}' if key else ''}"

    def close(self) -> None:
        """Let what is in course finish.

        1. What is being answered.
        2. The loops and the programs, which may still be used by it.
        Final: each database is one file with everything in it. When that cannot be, nothing is lost:
        what is missing in it is beside it, and the next start reads both.
        """
        if self._server is not None:
            self._server.close()
        if self._process is None:  # it did not get to open its data
            return
        self._process.stop()
        try:
            self.preparation.copies.gather()
        except (sqlite3.Error, OSError) as error:
            logger.warning(f"the last that was saved is still beside its database: {error}")
