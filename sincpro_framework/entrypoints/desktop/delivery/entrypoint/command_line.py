"""The command line of a desktop product: from the sources to the machine of a customer.

    python -m sincpro_framework.entrypoints.desktop run                      in the browser, from the sources
    python -m sincpro_framework.entrypoints.desktop run --screens http://127.0.0.1:5173 --port 8000
    python -m sincpro_framework.entrypoints.desktop check                    what would stop a build or a customer
    python -m sincpro_framework.entrypoints.desktop build                    the installer of this system
    python -m sincpro_framework.entrypoints.desktop build --draft            one to try here, with no key
    python -m sincpro_framework.entrypoints.desktop test                     that program, installed and opened
    python -m sincpro_framework.entrypoints.desktop test -k sale             what follows it is for pytest
    python -m sincpro_framework.entrypoints.desktop release --channel beta   offer it to the installed ones

Each works on the project of this folder, or of `--project`. What each tool says is in
`dist/desktop/work/logs/`.
"""

import argparse
import sys
from pathlib import Path

from sincpro_framework.entrypoints.desktop.core.domain.settings import Channel
from sincpro_framework.entrypoints.desktop.core.entrypoint.running import add_run_options, run
from sincpro_framework.entrypoints.desktop.core.infrastructure.system_folders import (
    development_data_folder,
)
from sincpro_framework.entrypoints.desktop.delivery.adapters.project_files import read_project
from sincpro_framework.entrypoints.desktop.delivery.domain.project import Project
from sincpro_framework.entrypoints.desktop.delivery.services.building import build
from sincpro_framework.entrypoints.desktop.delivery.services.checking import check
from sincpro_framework.entrypoints.desktop.delivery.services.development import (
    installation_of,
)
from sincpro_framework.entrypoints.desktop.delivery.services.releasing import release
from sincpro_framework.exceptions import FrameworkError


def _say(text: str) -> None:
    """How far it is, apart from what a script reads."""
    print(text, file=sys.stderr, flush=True)


def _run(project: Project, given: argparse.Namespace) -> int:
    """The product from its sources, with everything a packed one does but the window."""
    data_folder = given.data_folder or development_data_folder(project.manifest.identifier)
    installation = installation_of(project, data_folder, given.screens)
    if installation.screens is None:
        print(
            f"There are no screens in {project.manifest.frontend_output}: build them, or say the "
            "address of their development server with --screens",
            file=sys.stderr,
        )
    sys.path.insert(0, str(project.path(project.manifest.backend_folder)))
    asked = {"port": given.port, "use_copy": given.use_copy, "restore": given.restore}
    return run(installation.model_copy(update=asked), not given.no_browser)


def _check(project: Project, given: argparse.Namespace) -> int:
    """A sentence for each problem, and 1 when there is any."""
    problems = check(project)
    for problem in problems:
        print(problem)
    return 1 if problems else 0


def _build(project: Project, given: argparse.Namespace) -> int:
    """The files of this system, one in each line."""
    package = build(project, _say, given.draft)
    for name in package.checksums:
        print(project.packages / package.version / name)
    return 0


def _test(project: Project, given: argparse.Namespace) -> int:
    """The packed program, tested."""
    from sincpro_framework.entrypoints.desktop.delivery.services.testing import run_tests

    run_tests(project, _say, given.pytest_arguments)
    return 0


def _release(project: Project, given: argparse.Namespace) -> int:
    """The files to upload, in their order."""
    notes = given.notes.read_text(encoding="utf-8") if given.notes else None
    files = release(project, given.channel, given.version, notes, given.untested)
    for file in files:
        print(file)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m sincpro_framework.entrypoints.desktop")
    parser.add_argument(
        "--project", type=Path, default=Path(), help="the folder with desktop.build.yml"
    )
    commands = parser.add_subparsers(required=True, metavar="command")

    running = commands.add_parser("run", help="open it in the browser, from its sources")
    running.add_argument(
        "--screens", help="the address of the server where the screens are developed"
    )
    add_run_options(running)
    running.set_defaults(command=_run)

    checking = commands.add_parser("check", help="say what would stop a build or a customer")
    checking.set_defaults(command=_check)

    building = commands.add_parser("build", help="make the installer of this system")
    building.add_argument(
        "--draft",
        action="store_true",
        help="one to try on this machine: with no signing key, and whatever its files ask for",
    )
    building.set_defaults(command=_build)

    testing = commands.add_parser(
        "test", help="install and open what was built, and run the project's tests on it"
    )
    testing.set_defaults(command=_test)

    releasing = commands.add_parser(
        "release",
        help="write the files the installed programs read, once every system is built",
    )
    releasing.add_argument("--channel", type=Channel, choices=list(Channel), required=True)
    releasing.add_argument(
        "--version", help="another one than the project's: an older withdraws"
    )
    releasing.add_argument("--notes", type=Path, help="a file with what is new")
    releasing.add_argument(
        "--untested", action="store_true", help="offer it although nobody tested it"
    )
    releasing.set_defaults(command=_release)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the command `argv` names: 0 when it was done, 1 when it was refused, with the reasons on
    the error output.

    What `test` does not know is for pytest, with a `--` before it or with none: Poetry takes it out
    of what it runs.
    """
    parser = _parser()
    given, others = parser.parse_known_args(argv)
    if given.command is _test:
        given.pytest_arguments = [other for other in others if other != "--"]
    elif others:
        parser.error(f"unrecognized arguments: {' '.join(others)}")
    try:
        return given.command(read_project(given.project.resolve()), given)
    except FrameworkError as error:
        print(error, file=sys.stderr)
        return 1
