"""The installation a process works for, said in its environment.

    SINCPRO_DESKTOP_DATA_FOLDER              /home/ana/.local/share/com.example.pos
    SINCPRO_DESKTOP_FACTS                    {"identifier": "com.example.pos", "version": "4.0.0", …}
    SINCPRO_DESKTOP_PROGRAM__PRINTER_AGENT   {"name": "printer_agent", "path": "…", …}

Context: a project asks for its folders while its modules are imported, before anything of its own
has run, and also from a process it starts, which inherits this. A test points it at a folder of
its own by setting one variable.
"""

import os
from pathlib import Path

from sincpro_framework.entrypoints.desktop.core.domain.installation import (
    Installation,
    InstalledProgram,
    ProgramFacts,
)

DATA_FOLDER = "SINCPRO_DESKTOP_DATA_FOLDER"
FACTS = "SINCPRO_DESKTOP_FACTS"
PROGRAM = "SINCPRO_DESKTOP_PROGRAM__"


def write_installation(installation: Installation) -> None:
    """Every later question of this process, answered with `installation`."""
    os.environ[DATA_FOLDER] = str(installation.data_folder)
    os.environ[FACTS] = installation.facts.model_dump_json()
    for program in installation.programs:
        os.environ[f"{PROGRAM}{program.name.upper()}"] = program.model_dump_json()


def written_data_folder() -> Path | None:
    """The data folder somebody gave this process."""
    given = os.environ.get(DATA_FOLDER)
    return Path(given) if given else None


def written_facts() -> ProgramFacts | None:
    """Which program this is, when a start said it."""
    given = os.environ.get(FACTS)
    return ProgramFacts.model_validate_json(given) if given else None


def written_program(name: str) -> InstalledProgram | None:
    """The program of that name, when a start brought one."""
    given = os.environ.get(f"{PROGRAM}{name.upper()}")
    return InstalledProgram.model_validate_json(given) if given else None
