"""What a start does before any module of the project is loaded, so that they find their folders, their
settings and somewhere to write what goes wrong."""

import os

from sincpro_framework.entrypoints.desktop.core.adapters.settings_file import SettingsFile
from sincpro_framework.entrypoints.desktop.core.domain.folders import DesktopFolders
from sincpro_framework.entrypoints.desktop.core.domain.installation import Installation
from sincpro_framework.entrypoints.desktop.core.infrastructure.installation_variables import (
    write_installation,
)
from sincpro_framework.entrypoints.desktop.core.services.backups import DesktopBackups


def prepare_installation(installation: Installation) -> None:
    """Everything a project may ask for while its modules are imported.

    1. The data folder.
    2. What `desktop_folders()` and `desktop_program()` answer, in this process and the ones it
       starts.
    3. The name and version its logs and traces carry.
    4. The backup a person asked to restore, in the place of the data: also one a cut left half-way.
    Final: `desktop.yml` with every section, so reading one never fails for not being there.
    """
    folders = DesktopFolders(data=installation.data_folder)
    folders.data.mkdir(parents=True, exist_ok=True)
    write_installation(installation)
    facts = installation.facts
    os.environ.setdefault("APP_RELEASE", f"{facts.identifier}:{facts.version}")
    backups = DesktopBackups(folders, facts.identifier, facts.version)
    if installation.restore is not None:
        backups.restore(installation.restore)
    backups.put_in_place()
    SettingsFile(folders.settings, installation.template).complete()
