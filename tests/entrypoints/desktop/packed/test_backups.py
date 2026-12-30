"""The backups of a shop as its owner uses them: on another disk, the day they want to go back, the day
the data cannot be read and the day the computer is another one."""

import json
import shutil

import pytest

from .installed_shop import until


@pytest.fixture
def another_disk(tmp_path):
    """The folder the person chooses for the backups."""
    disk = tmp_path.resolve() / "the disk of José Peña"
    disk.mkdir()
    return disk


def test_a_backup_is_restored_here_and_in_another_computer(shop, install, another_disk):
    installed = install("3.5.0")
    installed.chosen = another_disk
    installed.open()
    installed.sell(times=2)
    assert json.loads(installed.ask("choose_folder")) == str(another_disk)
    assert installed.ask("back_up") == "1"
    installed.sell()

    installed.click("restore")
    until(lambda: installed.text("count") == "2", "the sales are the ones of the backup")
    installed.sell()
    installed.close()

    def its_disk_broke() -> bool:
        shutil.rmtree(installed.data_folder, ignore_errors=True)
        return not installed.data_folder.exists()

    until(its_disk_broke, "nothing is left but the other disk")
    installed.open()
    until(lambda: installed.text("count") == "0", "it is a new computer")
    installed.ask("choose_folder")
    installed.click("restore")
    until(lambda: installed.text("count") == "2", "everything is here again")


def test_data_that_cannot_be_read_is_recovered_from_the_own_page(shop, install, another_disk):
    """The person chooses a file that is no backup, and then the one the program knows."""
    installed = install("3.5.0")
    installed.chosen = another_disk
    installed.open()
    installed.sell(times=2)
    installed.ask("choose_folder")
    installed.ask("back_up")
    installed.close()
    database = installed.data_folder / "main.sqlite3"
    damaged = b"\xff" * database.stat().st_size
    database.write_bytes(damaged)
    letter = another_disk / "letter.zip"
    letter.write_text("a letter")
    installed.chosen = letter

    installed.open(allows_failure=True)
    assert installed.title == "Your data cannot be read"
    assert installed.actions == ["backup", "choose_backup", "again", "look", "report"]
    installed.choose("choose_backup")
    until(lambda: installed.title == "That backup was not opened", "the letter was refused")
    assert installed.actions == ["choose_backup", "again", "look", "report"]
    installed.choose("again")
    until(lambda: installed.title == "Your data cannot be read", "it is as it was")
    installed.choose("backup")

    until(lambda: installed.text("count") == "2", "the sales of the backup are there")
    [replaced] = installed.data_folder.glob("copies/replaced_*/main.sqlite3")
    assert replaced.read_bytes() == damaged, "somebody may still save something of it"
