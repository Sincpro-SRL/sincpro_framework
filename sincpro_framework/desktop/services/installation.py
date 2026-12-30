"""What a start does before any module of the project is loaded, so that they find their folders, their
settings and somewhere to write what goes wrong."""

import os

from sincpro_framework.desktop.adapters.settings_file import SettingsFile
from sincpro_framework.desktop.domain.folders import DesktopFolders
from sincpro_framework.desktop.domain.installation import Installation
from sincpro_framework.desktop.infrastructure.installation_variables import (
    write_installation,
)


def prepare_installation(installation: Installation) -> None:
    """Everything a project may ask for while its modules are imported.

    1. The data folder. Nothing in it is ever replaced.
    2. What `desktop_folders()` and `desktop_program()` answer, in this process and the ones it
       starts.
    3. The name and version its logs and traces carry.
    Final: `desktop.yml` with every section, so reading one never fails for not being there.
    """
    folders = DesktopFolders(data=installation.data_folder)
    folders.data.mkdir(parents=True, exist_ok=True)
    write_installation(installation)
    facts = installation.facts
    os.environ.setdefault("APP_RELEASE", f"{facts.identifier}:{facts.version}")
    SettingsFile(folders.settings, installation.template).complete()
