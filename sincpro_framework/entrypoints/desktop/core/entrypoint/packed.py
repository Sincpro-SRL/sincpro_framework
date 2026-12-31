"""The start of the packed program: what the installed backend runs.

main(Path(sys._MEIPASS) / "application.json")

example-shop-backend        under the window, which speaks to it over its standard streams
example-shop-backend run    in a console: a machine with no window, or a person looking for an error
"""

import argparse
import secrets
import sys
from multiprocessing import freeze_support
from pathlib import Path

from sincpro_framework.ddd.criteria import Predicates
from sincpro_framework.ddd.criteria.domain.written import WRITTEN_MODULES
from sincpro_framework.entrypoints.desktop.core.adapters.local_server import free_port
from sincpro_framework.entrypoints.desktop.core.domain.contract import Launch
from sincpro_framework.entrypoints.desktop.core.domain.installation import (
    Installation,
    InstalledProgram,
    ProgramFacts,
)
from sincpro_framework.entrypoints.desktop.core.entrypoint.running import add_run_options, run
from sincpro_framework.entrypoints.desktop.core.entrypoint.starting import (
    end_in_time,
    open_backend,
)
from sincpro_framework.entrypoints.desktop.core.infrastructure.runtime_lines import (
    RuntimeLines,
)
from sincpro_framework.entrypoints.desktop.core.infrastructure.system_folders import (
    system_data_folder,
)

EXECUTABLE = ".exe" if sys.platform == "win32" else ""
WRITTEN_FUNCTIONS = "written_functions.json"
"""The file beside the facts with the text of the conditions and the formulas (`WrittenModule`)."""


def _installed(facts_file: Path, launch: Launch) -> Installation:
    """What this start has, as `build` arranged it: `web/` and `programs/` in the folder of the
    program; the facts, and the template of `desktop.yml`, inside the backend."""
    facts = ProgramFacts.model_validate_json(facts_file.read_bytes())
    template = facts_file.with_name("settings.yml")
    return Installation(
        facts=facts,
        data_folder=launch.data_folder,
        screens=launch.program_folder / "web",
        template=template if template.exists() else None,
        programs=tuple(
            InstalledProgram(
                name=name,
                path=launch.program_folder / "programs" / f"{name}{EXECUTABLE}",
                address=f"http://127.0.0.1:{free_port()}",
                key=secrets.token_urlsafe(32),
            )
            for name in facts.programs
        ),
        key=launch.key,
        use_copy=launch.use_copy,
        restore=launch.restore,
    )


def _serve_the_window(facts_file: Path) -> int:
    """Open under the runtime, and end when it closes the input."""
    lines = RuntimeLines()
    backend = open_backend(_installed(facts_file, lines.launch()), lines.say)
    if backend is None:
        end_in_time(1)
        return 1
    lines.wait_until_closed()
    end_in_time(0)
    backend.close()
    return 0


def _run_in_the_console(facts_file: Path, arguments: list[str]) -> int:
    """`run`, with the package this program came in."""
    facts = ProgramFacts.model_validate_json(facts_file.read_bytes())
    parser = argparse.ArgumentParser(prog=Path(sys.argv[0]).name)
    add_run_options(
        parser.add_subparsers(required=True).add_parser("run", help=f"open {facts.name}")
    )
    given = parser.parse_args(arguments)
    launch = Launch(
        key=secrets.token_urlsafe(32),
        program_folder=Path(sys.executable).parent.parent,
        data_folder=given.data_folder or system_data_folder(facts.identifier),
        use_copy=given.use_copy,
        restore=given.restore,
    )
    installation = _installed(facts_file, launch).model_copy(update={"port": given.port})
    return run(installation, not given.no_browser)


def main(facts_file: Path, arguments: list[str]) -> int:
    """Start the packed program.

    1. What its conditions and formulas are read from, before anything of the project is loaded.
       Started from the sources there is no such file: they are read there.
    2. Its work, when it is one of the processes of a project that uses them: they start this same
       program, and `freeze_support` makes them do theirs instead of opening the product again.
       They load the project too, so the first step is of theirs as well.
    Final: the product, under its window or in a console.
    """
    written = facts_file.with_name(WRITTEN_FUNCTIONS)
    if written.exists():
        Predicates.carry(WRITTEN_MODULES.validate_json(written.read_bytes()))
    freeze_support()
    if arguments:
        return _run_in_the_console(facts_file, arguments)
    return _serve_the_window(facts_file)
