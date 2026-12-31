"""From the sources to the package a customer gets, with the command line a CI runs.

It is the only file of this directory whose windows are the ones that are delivered: no test can
drive them.
"""

import json
import os
import re
import socket
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from sincpro_framework.entrypoints.desktop.core.adapters.local_server import free_port
from sincpro_framework.entrypoints.desktop.core.entrypoint.packed import WRITTEN_FUNCTIONS
from sincpro_framework.entrypoints.desktop.delivery.adapters.installed_copy import (
    installed_copy,
)
from sincpro_framework.entrypoints.desktop.delivery.adapters.open_window import (
    DRIVEN_ON,
    SCREENS_ARE_OPEN,
)
from sincpro_framework.entrypoints.desktop.delivery.adapters.package_files import PackageFiles
from sincpro_framework.entrypoints.desktop.delivery.adapters.packed_backend import (
    LEFT_OUT,
    packed_modules,
)
from sincpro_framework.entrypoints.desktop.delivery.adapters.project_files import read_project
from sincpro_framework.entrypoints.desktop.delivery.adapters.window import SIGNING_KEY
from sincpro_framework.entrypoints.desktop.delivery.infrastructure.open_program import (
    OpenProgram,
)

from .installed_shop import InstalledShop, until
from .versions import copy_of_the_shop, new_key, replace

type Delivery = Callable[..., subprocess.CompletedProcess[str]]
"""The command line of the framework over one project."""


@pytest.fixture(scope="module")
def project_folder(tmp_path_factory) -> Path:
    """The shop, with a test among its own modules as many projects have them."""
    folder = tmp_path_factory.mktemp("delivery").resolve()
    shop = copy_of_the_shop(
        folder / "shop", "https://downloads.example.com/shop", new_key(folder)
    )
    (shop / "backend/shop/test_sales.py").write_text("import pytest\n")
    return shop


@pytest.fixture(scope="module")
def delivery(project_folder: Path) -> Delivery:
    environment = {**os.environ, SIGNING_KEY: str(project_folder.with_name("update.key"))}

    def run(*arguments: str) -> subprocess.CompletedProcess[str]:
        command = [sys.executable, "-m", "sincpro_framework.entrypoints.desktop", *arguments]
        ended = subprocess.run(
            command, cwd=project_folder, env=environment, capture_output=True, text=True
        )
        print(ended.stdout, ended.stderr, sep="\n")  # pytest shows it when the test fails
        return ended

    return run


@pytest.fixture(scope="module")
def built(delivery: Delivery) -> list[Path]:
    """What `build` says it made."""
    ended = delivery("build")
    assert ended.returncode == 0, ended.stderr
    return [Path(line) for line in ended.stdout.splitlines()]


def test_a_version_is_offered_only_after_its_own_tests_passed(
    delivery, project_folder, built
):
    assert delivery("check").stdout == ""
    assert built and all(file.exists() for file in built)

    refused = delivery("release", "--channel", "beta")
    assert (refused.returncode, refused.stdout) == (1, "")
    assert "was not tested" in refused.stderr

    check = project_folder / "tests/check_shop.py"
    replace(check, 'text_is(driver, "grams", "250 g")', 'text_is(driver, "grams", "300 g")')
    assert delivery("test").returncode == 1, "the scale does not weigh what it has to"
    assert "was not tested" in delivery("release", "--channel", "beta").stderr

    replace(check, 'text_is(driver, "grams", "300 g")', 'text_is(driver, "grams", "250 g")')
    assert delivery("test").returncode == 0
    released = delivery("release", "--channel", "beta").stdout.splitlines()

    assert [Path(line).name for line in released[-2:]] == ["release.json", "beta.json"]
    assert {Path(line) for line in released[:-2]} == set(built)
    offered = json.loads(Path(released[-1]).read_text())
    assert offered["version"] == "3.5.0" and all(
        platform["signature"] for platform in offered["platforms"].values()
    )


def test_a_customer_gets_nothing_that_tests_or_builds(project_folder, built):
    """Not the tests of the project, nor pytest, nor what drives a window or packs a program."""
    project = read_project(project_folder)
    [executable] = (project.program / "backend").glob(f"{project.backend_name}*")

    modules = packed_modules(executable)

    assert (
        "shop.sales" in modules
        and "sincpro_framework.entrypoints.desktop.core.entrypoint.packed" in modules
    )
    assert "shop.test_sales" not in modules
    assert [name for name in modules if name.startswith(tuple(LEFT_OUT))] == []
    # installed where the framework is developed, and nothing of the shop asks for them
    assert {"caio", "fastmcp", "pandas", "duckdb"}.isdisjoint(
        name.partition(".")[0] for name in modules
    )
    files = [
        file.relative_to(project.program).as_posix() for file in project.program.rglob("*")
    ]
    # A library may bring a folder of its own with that name, as pyarrow does.
    ours = re.compile(
        r"(^|/)(conftest\.py|test_[^/]*\.py|check_shop\.py|.*\.key(\.pub)?|__pycache__)$"
        r"|/_internal/((shop|sincpro_framework)/(.*/)?)?tests?$"
    )
    assert [file for file in files if ours.search(file)] == []


def test_the_code_of_the_project_does_not_travel(project_folder, built):
    """What it was compiled to does, and of its text only the conditions and the formulas, which are
    read from it: the shop has one, and every test of this directory opens it."""
    inside = read_project(project_folder).program / "backend" / "_internal"

    code = [file.relative_to(inside).as_posix() for file in (inside / "shop").rglob("*.py")]
    assert code and all(file.startswith("shop/migrations/") for file in code)
    carried = json.loads((inside / WRITTEN_FUNCTIONS).read_text("utf-8"))
    assert [one["text"] for one in carried["shop.sales"]["lambdas"]] == [
        "lambda sale: When(sale.total > 0, sale.number)"
    ]


def test_no_program_of_the_machine_can_drive_the_window_of_a_customer(
    project_folder, built, tmp_path
):
    """It has no WebDriver server, not even with the variable that opens the one the tests use."""
    project = read_project(project_folder)
    [package] = PackageFiles(project.packages).read(project.version)
    folder, port = tmp_path.resolve(), free_port()
    with installed_copy(project, package, folder) as program:
        shop = InstalledShop(program, folder / "data")
        OpenProgram(program, shop.data_folder, {"TAURI_WEBDRIVER_PORT": str(port)})
        (shop.data_folder / "logs/window.log").touch()
        try:
            until(lambda: SCREENS_ARE_OPEN in shop.log(), "it is open")
            assert DRIVEN_ON.search(shop.log()) is None
            with pytest.raises(ConnectionRefusedError):
                socket.create_connection(("127.0.0.1", port), 5)
        finally:
            shop.end_everything()
