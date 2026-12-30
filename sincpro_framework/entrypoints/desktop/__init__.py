"""An application made with the web and Python, as a program on the customer's machine: with or
without internet, and with its data beside it.

    from sincpro_framework.entrypoints.desktop import DesktopApplication, DesktopDatabase

    database = DesktopDatabase("main.sqlite3")

    application = DesktopApplication(
        gateway=FastApiGateway([sales]),
        migrations=Migrations([sales_migrations]),
    )

    python -m sincpro_framework.entrypoints.desktop run       in the browser, while it is developed
    python -m sincpro_framework.entrypoints.desktop build     the installer of this system

Three parts, each with its own layers:

    core/        Python, on the customer's machine: the backend, with its data and its backups
    runtime/     Rust, on the customer's machine: the window, which opens, closes and updates the program
    delivery/    Python, on our machines alone: what checks, builds, tests and releases the program

What has to work while Python is off, broken or being replaced is of the runtime. Everything else is of
the core. A project imports only from here.

It needs the `[desktop]` extra. See `docs/entrypoints/desktop.md`.
"""

from sincpro_framework.entrypoints.desktop.core.domain.backup import (
    BackupFacts,
    DesktopBackup,
)
from sincpro_framework.entrypoints.desktop.core.domain.exceptions import (
    BackupFolderMissing,
    BackupIsNewer,
    BackupRefused,
    BackupWithoutRoom,
    NotABackup,
    UnknownInstallation,
    UnknownProgram,
)
from sincpro_framework.entrypoints.desktop.core.domain.folders import DesktopFolders
from sincpro_framework.entrypoints.desktop.core.entrypoint.application import (
    DesktopApplication,
)
from sincpro_framework.entrypoints.desktop.core.entrypoint.database import DesktopDatabase
from sincpro_framework.entrypoints.desktop.core.entrypoint.installation import (
    DesktopProgram,
    desktop_backups,
    desktop_folders,
    desktop_program,
)
from sincpro_framework.entrypoints.desktop.core.services.backups import DesktopBackups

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
