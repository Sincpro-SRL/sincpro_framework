"""Where a project asks what is on this machine, from any of its modules.

    settings = build_config_obj(ShopSettings, str(desktop_folders().settings), "shop")
    printer = HttpClient("printer", desktop_program("printer_agent").address)
    desktop_backups().make()

Context: they are asked while the project is imported, so they answer from what the start wrote in
the environment. Outside of a start — a test, a migration being written — they answer from the
manifest of the repository, with the folder it is developed on.
"""

from pathlib import Path
from typing import Any

from sincpro_framework.entrypoints.desktop.core.adapters.installation_records import (
    InstallationRecords,
)
from sincpro_framework.entrypoints.desktop.core.adapters.settings_file import SettingsFile
from sincpro_framework.entrypoints.desktop.core.domain import exceptions
from sincpro_framework.entrypoints.desktop.core.domain.folders import DesktopFolders
from sincpro_framework.entrypoints.desktop.core.domain.installation import MANIFEST
from sincpro_framework.entrypoints.desktop.core.infrastructure.child_programs import (
    run_program,
)
from sincpro_framework.entrypoints.desktop.core.infrastructure.installation_variables import (
    DATA_FOLDER,
    written_data_folder,
    written_facts,
    written_program,
)
from sincpro_framework.entrypoints.desktop.core.infrastructure.system_folders import (
    development_data_folder,
)
from sincpro_framework.entrypoints.desktop.core.services.backups import DesktopBackups
from sincpro_framework.settings.adapters.yaml_file import load_yaml_file


def _manifest() -> tuple[Path, dict[str, Any]] | None:
    """The folder of the project this process runs in, and what its manifest says: the one of the
    current folder, or of one above."""
    here = Path.cwd()
    for folder in (here, *here.parents):
        if (folder / MANIFEST).exists():
            return folder, load_yaml_file(str(folder / MANIFEST))
    return None


def desktop_folders() -> DesktopFolders:
    """The folders of this installation.

        desktop_folders().settings   ->  /home/ana/.local/share/com.example.shop/desktop.yml

    1. The folder this start was given, which is ready.
    2. Outside of a start, the one somebody wrote in the environment, or else the one `run` uses
       with the sources of the program `desktop.build.yml` names; refused when nobody says which
       program this is.
    Final: the folder is there, and `desktop.yml` in it, as the project may read it now.
    """
    given = written_data_folder()
    if given is not None and DesktopFolders(data=given).settings.exists():
        return DesktopFolders(data=given)
    found = _manifest()
    if given is None and found is None:
        raise exceptions.UnknownInstallation(
            f"nobody said which program this is: set {DATA_FOLDER} to a folder, work inside a "
            f"project with a {MANIFEST}, or open it with "
            "`python -m sincpro_framework.entrypoints.desktop run`"
        )
    project, manifest = found or (Path(), {})
    folders = DesktopFolders(data=given or development_data_folder(manifest["identifier"]))
    if not folders.settings.exists():
        folders.data.mkdir(parents=True, exist_ok=True)
        template = manifest.get("settings")
        SettingsFile(folders.settings, project / template if template else None).complete()
    return folders


def desktop_backups() -> DesktopBackups:
    """The backups of this installation: everything the customer saved, on another disk.

        desktop_backups().use_folder(Path("E:/"))
        desktop_backups().make()

    Outside of a start, the program is the one its folder is named after, in the version that opened
    it last.
    """
    folders = desktop_folders()
    facts = written_facts()
    opened_by = InstallationRecords(folders).memory().version or "0.0.0"
    return DesktopBackups(
        folders,
        facts.identifier if facts else folders.data.name,
        facts.version if facts else opened_by,
        SettingsFile(folders.settings).read().backups.retained,
    )


class DesktopProgram:
    """A program in another language, which the manifest declares and the package brings."""

    def __init__(self, name: str, path: Path, address: str, key: str) -> None:
        self.name = name
        self.path = path
        self.address = address
        """Where it answers, when it is one of those always on."""
        self.key = key
        """What it asks for: it was given it when it was started."""

    def run(self, arguments: list[str]) -> str:
        """Run it until it ends: what it wrote, or `CalledProcessError` with what it said.

        desktop_program("converter").run(["in.tiff", "out.png"])
        """
        return run_program(self.path, arguments)


def desktop_program(name: str) -> DesktopProgram:
    """The program the manifest calls `name`.

        desktop_program("printer_agent").address   ->  "http://127.0.0.1:51234"

    Outside of a start nothing has opened it, so its address answers nothing.
    """
    written = written_program(name)
    if written is not None:
        return DesktopProgram(written.name, written.path, written.address, written.key)
    found = _manifest()
    if found is not None:
        folder, manifest = found
        for program in manifest.get("programs", []):
            if program["name"] == name:
                return DesktopProgram(
                    name, folder / program["path"], "http://127.0.0.1:0", ""
                )
    raise exceptions.UnknownProgram(
        f"no program is called {name!r}: declare it under `programs` in {MANIFEST}"
    )
