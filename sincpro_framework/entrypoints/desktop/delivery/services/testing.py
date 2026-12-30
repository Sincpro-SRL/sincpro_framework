"""The program tested as a customer gets it, before any customer does."""

import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

from sincpro_framework.entrypoints.desktop.delivery.adapters.installed_copy import (
    installed_copy,
)
from sincpro_framework.entrypoints.desktop.delivery.adapters.open_window import (
    SCREENS_ARE_OPEN,
)
from sincpro_framework.entrypoints.desktop.delivery.adapters.package_files import PackageFiles
from sincpro_framework.entrypoints.desktop.delivery.adapters.window import Window
from sincpro_framework.entrypoints.desktop.delivery.domain import exceptions
from sincpro_framework.entrypoints.desktop.delivery.domain.built_package import BuiltPackage
from sincpro_framework.entrypoints.desktop.delivery.domain.project import Project
from sincpro_framework.entrypoints.desktop.delivery.domain.tested_program import (
    TESTED_PROGRAM,
    TestedProgram,
)
from sincpro_framework.entrypoints.desktop.delivery.infrastructure.checksums import checksum
from sincpro_framework.entrypoints.desktop.delivery.infrastructure.open_program import (
    OpenProgram,
)
from sincpro_framework.entrypoints.desktop.delivery.infrastructure.this_system import (
    platform_name,
)

PLUGIN = "sincpro_framework.entrypoints.desktop.delivery.plugin"


def _built(project: Project) -> BuiltPackage:
    """What `build` made here for this version, unless something changed since."""
    packages = PackageFiles(project.packages)
    platform, version = platform_name(), project.version
    found = [one for one in packages.read(version) if one.platform == platform]
    if not found:
        raise exceptions.DeliveryRefused(
            f"{version} is not built for {platform}: run `build` first"
        )
    package = found[0]
    folder = packages.of(version)
    files = {name: checksum(folder / name) for name in package.checksums}
    if files != package.checksums or checksum(project.program) != package.program:
        raise exceptions.DeliveryRefused(
            f"what is in {project.program.parent} changed after {version} was built: build it again"
        )
    return package


def _open_as_a_customer(installed: Path, data_folder: Path) -> None:
    """Open an installed program with nothing that drives it, wait for its screens and end it."""
    log = data_folder / "logs" / "window.log"
    program = OpenProgram(installed, data_folder)
    program.wait(
        lambda: log.exists() and SCREENS_ARE_OPEN in log.read_text(encoding="utf-8"),
        "its screens were open",
    )
    program.end()


def run_tests(
    project: Project, say: Callable[[str], None], pytest_arguments: Sequence[str] = ()
) -> None:
    """Test what `build` made, and write beside it that it was tested.

    1. The package, installed as a person would in a folder that is deleted, and opened on a
       machine with no data until its screens are there: every migration runs in it.
    2. The same window with a WebDriver server, over that same backend and those same screens.
    3. The tests of the project, with pytest and its arguments. What each leaves — its data, its
       logs, the picture of a window that failed — is in `work/tests`.
    Final: `is_tested`, which `release` asks for. A test that fails refuses it.
    """
    package = _built(project)
    say(f"Installing {project.version} as a customer does, and opening it")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        folder = Path(temporary).resolve()  # macOS: the window does not open through a link
        with installed_copy(project, package, folder) as installed:
            _open_as_a_customer(installed, folder / "data")

    tests = project.manifest.tests
    if tests is None:
        say("The manifest has no `tests`: that it opens is everything that was tested")
    else:
        say("Compiling the same window with a WebDriver server, for the tests to drive it")
        window = Window(project, has_webdriver=True)
        window.prepare()
        tested = TestedProgram(window=window.build_program(), program_folder=project.program)
        places = ["-p", PLUGIN, f"--basetemp={project.work / 'tests'}", str(tests)]
        command = [sys.executable, "-m", "pytest", *places, *pytest_arguments]
        environment = {**os.environ, TESTED_PROGRAM: tested.model_dump_json()}
        if subprocess.run(command, cwd=project.folder, env=environment).returncode:
            raise exceptions.DeliveryRefused(
                "the tests of the project did not pass: this package is not released"
            )
    PackageFiles(project.packages).write(package.model_copy(update={"is_tested": True}))
