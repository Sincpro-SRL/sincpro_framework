"""The installation a project has on the machine where it is developed: nothing is packed yet."""

import secrets
import sys
from pathlib import Path

from sincpro_framework.entrypoints.desktop.core.adapters.local_server import free_port
from sincpro_framework.entrypoints.desktop.core.domain.installation import (
    Installation,
    InstalledProgram,
)
from sincpro_framework.entrypoints.desktop.delivery.domain.manifest import DeclaredProgram
from sincpro_framework.entrypoints.desktop.delivery.domain.project import Project


def program_file(project: Project, declared: DeclaredProgram) -> Path:
    """The executable of a program of the manifest; the `.exe` of Windows may be left out."""
    file = project.path(declared.path)
    if sys.platform == "win32" and not file.suffix:
        return file.with_suffix(".exe")
    return file


def installation_of(
    project: Project, data_folder: Path, screens: Path | str | None = None
) -> Installation:
    """The start of a project from its sources, with everything a packed one would have.

    `screens` are the ones of a development server; the built ones otherwise, when they are there.
    """
    manifest = project.manifest
    built = project.path(manifest.frontend_output)
    return Installation(
        facts=project.facts,
        data_folder=data_folder,
        screens=screens or (built if built.is_dir() else None),
        template=project.path(manifest.settings) if manifest.settings else None,
        programs=tuple(
            InstalledProgram(
                name=declared.name,
                path=program_file(project, declared),
                address=f"http://127.0.0.1:{free_port()}",
                key=secrets.token_urlsafe(32),
            )
            for declared in manifest.programs
        ),
        key=secrets.token_urlsafe(32),
    )
