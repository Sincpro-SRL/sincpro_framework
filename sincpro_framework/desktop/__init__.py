"""An application made with the web and Python, as a program on the customer's machine: with or
without internet, and with its data beside it.

    from sincpro_framework.desktop import DesktopApplication, DesktopDatabase

    database = DesktopDatabase("main.sqlite3")

    application = DesktopApplication(
        gateway=FastApiGateway([sales]),
        migrations=Migrations([sales_migrations]),
    )

    python -m sincpro_framework.desktop run       in the browser, while it is developed
    python -m sincpro_framework.desktop build     the installer of this system

Two processes run on that machine. The runtime — a window made with Tauri, in `runtime/` — opens,
closes and updates the program. The backend is the project's own, started here: its settings, its
log, the copy and the migrations of its data, its API and its screens. `delivery/` checks, builds,
tests and releases the program; it is of our machines, and no customer has it.

It needs the `[desktop]` extra. See `docs/entrypoints/desktop.md`.
"""

from sincpro_framework.desktop.domain.backup import BackupFacts, DesktopBackup
from sincpro_framework.desktop.domain.exceptions import (
    BackupFolderMissing,
    BackupIsNewer,
    BackupRefused,
    BackupWithoutRoom,
    NotABackup,
    UnknownInstallation,
    UnknownProgram,
)
from sincpro_framework.desktop.domain.folders import DesktopFolders
from sincpro_framework.desktop.entrypoint.application import DesktopApplication
from sincpro_framework.desktop.entrypoint.database import DesktopDatabase
from sincpro_framework.desktop.entrypoint.installation import (
    DesktopProgram,
    desktop_backups,
    desktop_folders,
    desktop_program,
)
from sincpro_framework.desktop.services.backups import DesktopBackups

__all__ = [
    "BackupFacts",
    "BackupFolderMissing",
    "BackupIsNewer",
    "BackupRefused",
    "BackupWithoutRoom",
    "DesktopApplication",
    "DesktopBackup",
    "DesktopBackups",
    "DesktopDatabase",
    "DesktopFolders",
    "DesktopProgram",
    "NotABackup",
    "UnknownInstallation",
    "UnknownProgram",
    "desktop_backups",
    "desktop_folders",
    "desktop_program",
]
