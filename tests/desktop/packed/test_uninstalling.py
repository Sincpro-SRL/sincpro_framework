"""What the uninstaller of Windows leaves. On the other systems a person deletes the program's own
file, and nothing of it runs."""

import subprocess
import sys

import pytest

from .installed_shop import InstalledShop, until

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows has an uninstaller")


def uninstall(installed: InstalledShop, *options: str) -> None:
    """Uninstall as the settings of Windows do, with no question. `_?=` makes it wait for its end,
    and has to be its last word."""
    folder = installed.tested.window.parent
    command = [f'"{folder / "uninstall.exe"}"', "/S", *options, f"_?={folder}"]
    subprocess.run(" ".join(command), check=True)


def test_uninstalling_an_open_program_leaves_only_what_the_person_saved(install):
    installed = install("3.5.0")
    installed.open()
    installed.sell(times=2)
    (installed.program_folder / "backend/of_before.txt").write_text("of an older version")

    uninstall(installed)

    assert not installed.is_running
    assert [file.name for file in installed.program_folder.rglob("*")] == ["uninstall.exe"]
    assert (installed.data_folder / "main.sqlite3").exists()
    another_day = install("4.0.0")
    another_day.open()
    until(lambda: another_day.text("count") == "2", "the sales are there")


def test_what_the_person_saved_is_deleted_when_they_ask_for_it(install):
    installed = install("3.5.0")
    installed.open()
    installed.sell()
    installed.close()

    uninstall(installed, "/DELETEAPPDATA")

    assert not installed.data_folder.exists()
