"""The files a project is read from: its manifest and its `pyproject.toml`."""

import tomllib
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from sincpro_framework.entrypoints.desktop.core.domain.installation import MANIFEST
from sincpro_framework.entrypoints.desktop.core.domain.version import ProgramVersion
from sincpro_framework.entrypoints.desktop.delivery.domain import exceptions
from sincpro_framework.entrypoints.desktop.delivery.domain.manifest import Manifest
from sincpro_framework.entrypoints.desktop.delivery.domain.project import Project
from sincpro_framework.settings import build_config_obj


def _requirements(written: dict[str, Any]) -> tuple[str, ...]:
    """What a `pyproject.toml` asks for, its extras too. The groups of who develops are not: no
    customer has them.

    [project] dependencies = ["sincpro-framework[desktop]"]     ->  ("sincpro-framework[desktop]",)
    [tool.poetry.dependencies] httpx = "^0.28", python = "…"    ->  ("httpx",)
    """
    project = written.get("project", {})
    asked = [*project.get("dependencies", [])]
    for extra in project.get("optional-dependencies", {}).values():
        asked += extra
    for name, said in (
        written.get("tool", {}).get("poetry", {}).get("dependencies", {}).items()
    ):
        extras = said.get("extras", []) if isinstance(said, dict) else []
        if name != "python":
            asked.append(f"{name}[{','.join(extras)}]" if extras else name)
    return tuple(asked)


def _python_project(manifest: Manifest, folder: Path) -> tuple[str, tuple[str, ...]]:
    """The version of the Python project and what it asks for, in the folder of the backend or beside
    the manifest."""
    files = [folder / manifest.backend_folder / "pyproject.toml", folder / "pyproject.toml"]
    for file in files:
        if file.exists():
            written = tomllib.loads(file.read_text(encoding="utf-8"))
            tables = (written.get("project", {}), written.get("tool", {}).get("poetry", {}))
            for table in tables:
                if "version" in table:
                    return ProgramVersion.read(table["version"]).text, _requirements(written)
    raise exceptions.InvalidProject(
        f"no version was found in {' nor in '.join(str(file) for file in files)}: the program has "
        "the one of its Python project"
    )


def read_project(folder: Path) -> Project:
    """The project of `folder`; refused with the line of what is wrong in its manifest."""
    file = folder / MANIFEST
    if not file.exists():
        raise exceptions.InvalidProject(
            f"{folder} has no {MANIFEST}: work in the folder of the project, or say where it is "
            "with --project"
        )
    try:
        manifest = build_config_obj(Manifest, str(file))
    except ValidationError as error:
        raise exceptions.InvalidProject("\n".join(error.__notes__)) from error
    version, requirements = _python_project(manifest, folder)
    return Project(
        folder=folder, manifest=manifest, version=version, requirements=requirements
    )
