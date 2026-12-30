"""`python -m sincpro_framework.entrypoints.desktop`: what a developer, a Makefile and a CI read of it."""

import runpy
import subprocess
import sys

import httpx
import pytest

from sincpro_framework.entrypoints.desktop.core.infrastructure.installation_variables import (
    DATA_FOLDER,
)
from sincpro_framework.entrypoints.desktop.core.infrastructure.system_folders import (
    development_data_folder,
    system_data_folder,
)
from sincpro_framework.entrypoints.desktop.delivery.entrypoint import command_line
from sincpro_framework.entrypoints.desktop.delivery.entrypoint.command_line import main
from sincpro_framework.entrypoints.desktop.delivery.services import testing

from .conftest import replace


def test_check_says_each_problem_in_a_line_and_ends_with_one(shop, capsys):
    replace(shop / "backend/shop_desktop.py", 'programs=["scale"]', 'programs=["printer"]')

    assert main(["--project", str(shop), "check"]) == 1

    said = capsys.readouterr().out.splitlines()
    assert "programs: scale is not built: there is no file in tools/scale" in said
    assert any("the program 'printer' is always on" in line for line in said)


def test_a_refusal_is_a_sentence_on_the_errors_and_not_a_trace(shop, capsys):
    assert main(["--project", str(shop), "release", "--channel", "stable"]) == 1
    assert main(["--project", str(shop.parent), "check"]) == 1

    said = capsys.readouterr()
    assert said.out == ""
    assert "has no package: build 3.5.0 first" in said.err
    assert "has no desktop.build.yml" in said.err
    assert "Traceback" not in said.err


def test_run_opens_the_project_with_its_screens_from_where_they_are_developed(
    shop, monkeypatch
):
    opened = []
    monkeypatch.setattr(command_line, "run", lambda *given: opened.append(given) or 0)
    monkeypatch.setattr(sys, "path", [*sys.path])
    options = ["--screens", "http://127.0.0.1:5173", "--port", "8000", "--no-browser"]

    assert (
        main(["--project", str(shop), "run", "--data-folder", str(shop / "data"), *options])
        == 0
    )

    [(installation, opens_browser)] = opened
    assert (installation.screens, installation.port) == ("http://127.0.0.1:5173", 8000)
    assert (installation.data_folder, opens_browser) == (shop / "data", False)
    assert installation.programs[0].name == "scale"
    assert sys.path[0] == str(shop / "backend")


def test_run_works_on_the_folder_the_machine_says(shop, monkeypatch):
    """A machine with no window and its data on another disk; the command has the last word."""
    opened = []
    monkeypatch.setattr(command_line, "run", lambda *given: opened.append(given[0]) or 0)
    monkeypatch.setattr(sys, "path", [*sys.path])
    monkeypatch.setenv(DATA_FOLDER, str(shop / "of_the_machine"))

    main(["--project", str(shop), "run"])
    main(["--project", str(shop), "run", "--data-folder", str(shop / "of_the_command")])

    folders = [installation.data_folder for installation in opened]
    assert folders == [shop / "of_the_machine", shop / "of_the_command"]


def test_run_in_a_console_touches_nothing_of_the_installed_program(
    shop, monkeypatch, tmp_path
):
    monkeypatch.delenv(DATA_FOLDER, raising=False)
    for variable in ("HOME", "USERPROFILE", "LOCALAPPDATA", "XDG_DATA_HOME"):
        monkeypatch.setenv(variable, str(tmp_path / "home"))
    command = [
        sys.executable,
        "-m",
        "sincpro_framework.entrypoints.desktop",
        "run",
        "--no-browser",
    ]

    with subprocess.Popen(command, cwd=shop, stdout=subprocess.PIPE, text=True) as console:
        try:
            assert console.stdout is not None
            first = next(line.strip() for line in console.stdout if line.startswith("http"))
            with httpx.Client(follow_redirects=True, timeout=30) as person:
                person.get(first)
                sales = person.get(f"{first.partition('/start/')[0]}/api/shop/sales")
        finally:
            console.terminate()

    assert sales.json()["sales"] == []
    assert console.returncode == 0 or sys.platform == "win32"  # there it is ended at once
    assert (development_data_folder("com.example.shop") / "main.sqlite3").exists()
    assert not system_data_folder("com.example.shop").exists()


@pytest.mark.parametrize("separator", [[], ["--"]])
def test_what_follows_test_is_for_pytest(shop, monkeypatch, separator):
    """Poetry, which runs it in most projects, takes the `--` out."""
    asked = []
    monkeypatch.setattr(testing, "run_tests", lambda *given: asked.append(given[2]))
    options = ["-k", "a sale", "tests/desktop/test_sales.py", "--maxfail=1"]

    assert main(["--project", str(shop), "test", *separator, *options]) == 0

    assert asked == [options]


def test_an_option_no_command_has_is_refused(shop, capsys):
    with pytest.raises(SystemExit) as ended:
        main(["--project", str(shop), "build", "--drfat"])

    assert ended.value.code == 2
    assert "unrecognized arguments: --drfat" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["run", "check", "build", "test", "release"])
def test_it_is_a_module_and_each_command_explains_itself(command, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["desktop", command, "--help"])

    with pytest.raises(SystemExit) as ended:
        runpy.run_module("sincpro_framework.entrypoints.desktop", run_name="__main__")

    assert ended.value.code == 0
    assert f"sincpro_framework.entrypoints.desktop {command}" in capsys.readouterr().out
