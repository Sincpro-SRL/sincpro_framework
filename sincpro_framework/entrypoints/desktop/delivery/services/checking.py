"""What would stop a build, or a customer, said before anything is built."""

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

from sincpro_framework.entrypoints.desktop.delivery.adapters.packed_files import (
    files_for_a_newer_system,
)
from sincpro_framework.entrypoints.desktop.delivery.adapters.window import SIGNING_KEY
from sincpro_framework.entrypoints.desktop.delivery.domain import exceptions
from sincpro_framework.entrypoints.desktop.delivery.domain.inspection import Inspection
from sincpro_framework.entrypoints.desktop.delivery.domain.project import Project
from sincpro_framework.entrypoints.desktop.delivery.infrastructure.tools import run_tool
from sincpro_framework.entrypoints.desktop.delivery.services.development import program_file

INSPECTION = "sincpro_framework.entrypoints.desktop.delivery.entrypoint.inspection"
TOOLS = {
    "npm": "it builds the screens: install Node from https://nodejs.org",
    "cargo": "it compiles the window: install Rust from https://rustup.rs",
}
"""What a build asks of the machine, and what for."""
WEB_VIEW = "webkit2gtk-4.1"
"""What the window is made with on Linux; the other systems bring their own."""


def _path_problems(project: Project) -> Iterator[str]:
    """The paths of the manifest where there is nothing."""
    manifest = project.manifest
    backend = project.path(manifest.backend_folder)
    written = {
        "icon": manifest.icon,
        "backend_folder": manifest.backend_folder,
        "frontend_folder": manifest.frontend_folder,
        **({"settings": manifest.settings} if manifest.settings else {}),
        **({"updates.public_key": manifest.updates.public_key} if manifest.updates else {}),
        **{f"backend_files: {file}": file for file in manifest.backend_files},
    }
    for key, path in written.items():
        if not project.path(path).exists():
            yield f"{key}: there is nothing in {path.as_posix()}"
    for file in manifest.backend_files:
        if not project.path(file).is_relative_to(backend):
            yield (
                f"backend_files: {file} is outside of {manifest.backend_folder}: the code finds a "
                "packed file from its own folder"
            )
    for declared in manifest.programs:
        if not program_file(project, declared).is_file():
            place = declared.path.as_posix()
            yield f"programs: {declared.name} is not built: there is no file in {place}"


def _tool_problems() -> Iterator[str]:
    """The tools this machine does not have."""
    for name, reason in TOOLS.items():
        if shutil.which(name) is None:
            yield f"{name} is not installed: {reason}"
    if importlib.util.find_spec("PyInstaller") is None:
        yield (
            "PyInstaller is not installed: it packs the backend. Install with: "
            "pip install sincpro-framework[desktop]"
        )
    if sys.platform == "linux":
        asked = ["pkg-config", "--exists", WEB_VIEW]
        if (
            shutil.which("pkg-config") is None
            or subprocess.run(asked, check=False).returncode
        ):
            yield f"{WEB_VIEW} is not installed: the window is made with it"


def inspected(project: Project) -> Inspection:
    """What the project says of itself, loaded in a process and on a data folder of its own."""
    log = project.work / "logs" / "inspection.log"
    with tempfile.TemporaryDirectory() as folder:
        answer = Path(folder) / "answer.json"
        command = [sys.executable, "-m", INSPECTION, str(project.folder), f"{folder}/data"]
        try:
            run_tool([*command, str(answer)], project.folder, log)
        except exceptions.ToolFailed as error:
            return Inspection(problems=(f"the project could not be loaded: {error}",))
        found = Inspection.model_validate_json(answer.read_bytes())
    if found.problems:
        said = (*found.problems, f"(what the project wrote while it was loaded is in {log})")
        return found.model_copy(update={"problems": said})
    return found


def system_problems(project: Project) -> list[str]:
    """The packed files that would not open on the oldest system the manifest says."""
    minimum = project.manifest.minimum_system.macos
    newer = files_for_a_newer_system(project.program, minimum)
    if not newer:
        return []
    return [
        f"{len(newer)} packed files ask for a newer system than `minimum_system.macos`, "
        f"{minimum}. They come from the Python and the libraries of this machine: build with "
        "ones made for older systems, as the installer of python.org, or raise the minimum",
        *[f"  {file}" for file in newer[:10]],
    ]


def machine_problems(project: Project, is_draft: bool = False) -> list[str]:
    """What the manifest names and is not there, and what this machine does not have."""
    problems = [*_path_problems(project), *_tool_problems()]
    if project.manifest.updates and not is_draft and not os.environ.get(SIGNING_KEY):
        problems.append(
            f"{SIGNING_KEY} is not set: the installed programs accept only what that key signed. "
            "`build --draft` makes a program to try here without it"
        )
    return problems


def check(project: Project) -> list[str]:
    """Everything that would stop a build or a customer, a sentence each; empty when all is well.

    1. The files the manifest names, and the tools of this machine.
    2. The project loaded: its application, its programs, its migrations and its models.
    Final: what is packed, when something is: a file that asks for a newer system.
    """
    problems = machine_problems(project)
    problems += inspected(project).problems
    return problems + system_problems(project)
