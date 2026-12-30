"""Where a project finds its data and its programs, asked from any of its modules."""

import json
import logging

import pytest

from sincpro_framework.entrypoints.desktop import (
    UnknownInstallation,
    UnknownProgram,
    desktop_folders,
    desktop_program,
)
from sincpro_framework.entrypoints.desktop.core.infrastructure.installation_variables import (
    DATA_FOLDER,
)
from sincpro_framework.entrypoints.desktop.core.infrastructure.program_log import LogLine
from sincpro_framework.entrypoints.desktop.core.infrastructure.system_folders import (
    development_data_folder,
)
from sincpro_framework.exceptions import ProgrammingError

MANIFEST = """\
identifier: com.example.shop
programs:
  - name: scale
    path: tools/scale
"""


@pytest.fixture
def outside_of_a_start(monkeypatch, tmp_path):
    """A console in a folder, on a machine whose person never opened the program."""
    monkeypatch.delenv(DATA_FOLDER, raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    for variable in ("HOME", "USERPROFILE", "LOCALAPPDATA"):
        monkeypatch.setenv(variable, str(tmp_path / "home"))
    (tmp_path / "project/backend").mkdir(parents=True)
    monkeypatch.chdir(tmp_path / "project/backend")
    return tmp_path / "project"


def test_a_start_says_where_the_data_is(outside_of_a_start, monkeypatch, tmp_path):
    monkeypatch.setenv(DATA_FOLDER, str(tmp_path / "data"))

    folders = desktop_folders()

    assert folders.data == tmp_path / "data"
    assert folders.database("main.sqlite3") == tmp_path / "data/main.sqlite3"
    assert "channel: stable" in folders.settings.read_text(encoding="utf-8")


def test_a_script_of_the_project_works_on_the_data_it_is_developed_with(outside_of_a_start):
    (outside_of_a_start / "desktop.build.yml").write_text(MANIFEST)

    assert desktop_folders().data == development_data_folder("com.example.shop")
    assert desktop_program("scale").path == outside_of_a_start / "tools/scale"
    with pytest.raises(UnknownProgram, match="declare it under `programs`"):
        desktop_program("printer")


def test_nobody_said_which_program_this_is(outside_of_a_start):
    with pytest.raises(UnknownInstallation, match=f"set {DATA_FOLDER} to a folder"):
        desktop_folders()


@pytest.mark.parametrize("name", ["main.db", "shops/main.sqlite3", "../main.sqlite3"])
def test_a_database_that_would_not_be_copied_is_refused(
    name, outside_of_a_start, monkeypatch
):
    monkeypatch.setenv(DATA_FOLDER, str(outside_of_a_start))

    with pytest.raises(ProgrammingError, match="end in .sqlite3, and its place is the data"):
        desktop_folders().database(name)


def test_every_line_of_the_log_is_json_whatever_a_library_writes():
    said = "{'port': 1}\nand another line"
    record = logging.LogRecord("library", logging.INFO, __file__, 1, said, None, None)

    written = LogLine().format(record)

    assert "\n" not in written
    assert json.loads(written)["event"] == said
