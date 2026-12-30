"""What only Windows has: an installer that a person opens by hand over the program there is, and an
uninstaller — on the other systems they replace or delete the program's own file, and nothing of ours
runs —; and what it does not bring."""

import subprocess
import sys

import pytest

from .installed_shop import InstalledShop, until

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="it is of Windows")


def uninstall(installed: InstalledShop, *options: str) -> None:
    """Uninstall as the settings of Windows do, with no question. `_?=` makes it wait for its end,
    and has to be its last word."""
    folder = installed.tested.window.parent
    command = [f'"{folder / "uninstall.exe"}"', "/S", *options, f"_?={folder}"]
    subprocess.run(" ".join(command), check=True)


def test_the_data_is_in_the_folder_of_a_person_with_an_accent(install):
    """The other tests have it where Windows says, and on the machine of a CI that is in English."""
    installed = install("3.5.0")
    theirs = InstalledShop(
        installed.tested.window, installed.program_folder.with_name("Años de José")
    )
    theirs.open()
    theirs.sell(times=2)
    theirs.close()

    theirs.open()
    until(lambda: theirs.text("count") == "2", "the sales are there")


def test_the_program_brings_the_time_zones(install):
    """Python asks the system for them, and Windows has its own with other names."""
    zones = install("3.5.0").program_folder / "backend/_internal/tzdata/zoneinfo"

    assert (zones / "America/La_Paz").is_file()


def test_the_installer_of_a_memory_stick_updates_an_open_program(shop, install):
    """A machine that never has internet: somebody brings the installer of 4.0.0 and opens it."""
    installed = install("3.5.0")
    installed.open()
    installed.sell(times=2)
    of_before = installed.program_folder / "backend/of_before.txt"
    of_before.write_text("of 3.5.0")

    [package] = shop.packages.read("4.0.0")
    [installer] = [name for name in package.installers if name.endswith("-setup.exe")]
    opened = f'"{shop.packages.of("4.0.0") / installer}" /S /D={installed.program_folder}'
    subprocess.run(opened, check=True)

    assert not installed.is_running
    assert not of_before.exists()
    assert not (installed.program_folder / "being_installed").exists()
    installed.open()
    until(lambda: installed.text("count") == "2", "the sales are there")
    assert installed.state()["version"] == "4.0.0"
    assert (installed.data_folder / "copies/main_of_3.5.0_before_4.0.0.sqlite3").exists()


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
