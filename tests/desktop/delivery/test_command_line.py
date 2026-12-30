"""`python -m sincpro_framework.desktop`: what a developer, a Makefile and a CI read of it."""

import runpy
import sys

import pytest

from sincpro_framework.desktop.delivery.entrypoint import command_line
from sincpro_framework.desktop.delivery.entrypoint.command_line import main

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


@pytest.mark.parametrize("command", ["run", "check", "build", "test", "release"])
def test_it_is_a_module_and_each_command_explains_itself(command, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["desktop", command, "--help"])

    with pytest.raises(SystemExit) as ended:
        runpy.run_module("sincpro_framework.desktop", run_name="__main__")

    assert ended.value.code == 0
    assert f"sincpro_framework.desktop {command}" in capsys.readouterr().out
