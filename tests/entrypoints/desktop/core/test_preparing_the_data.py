"""The data of a customer, taken to the version of the program that opens it: copied before anything
changes it, put back when that does not finish, and never opened by a program that does not know
it."""

import json
import os
import sqlite3
from pathlib import Path
from threading import Timer

import pytest

from sincpro_framework.entrypoints.desktop.core.adapters.database_copies import DatabaseCopies
from sincpro_framework.entrypoints.desktop.core.domain import exceptions
from sincpro_framework.entrypoints.desktop.core.domain.contract import FailureCode, Preparing
from sincpro_framework.entrypoints.desktop.core.domain.folders import DesktopFolders
from sincpro_framework.entrypoints.desktop.core.infrastructure.whole_files import write_whole
from sincpro_framework.entrypoints.desktop.core.services.data_preparation import (
    DataPreparation,
)
from tests.entrypoints.desktop.core.shop import SALES, ShopRelease, content, sales_of, sell


class Installation:
    """The machine of a customer: one data folder, opened by whichever release is installed."""

    def __init__(self, releases: Path, data: Path) -> None:
        self.releases, self.data = releases, data
        self.data.mkdir()

    def open(self, version: str, use_copy: bool = False) -> list[Preparing]:
        """Every state the start of `version` says until the data is ready."""
        shop = ShopRelease(version, self.releases, self.data)
        said: list[Preparing] = []
        try:
            DataPreparation(shop.folders, shop.migrations, version).prepare(
                said.append, use_copy
            )
        finally:
            shop.close()
        return said

    def refusal(self, version: str, use_copy: bool = False):
        with pytest.raises(exceptions.StartRefused) as refused:
            self.open(version, use_copy)
        return refused.value.failed

    def copies(self, kind: str = "_before_") -> list[str]:
        """Those made before an update, unless asked for `_set_aside_` or `_unfinished`."""
        folder = self.data / "copies"
        files = sorted(one.name for one in folder.iterdir()) if folder.exists() else []
        return [one for one in files if kind in one]

    def goes_back_to_the_first_day_of_its_clock(self) -> None:
        """What an old computer does each morning once its battery ended: every file it has is of
        years later."""
        for copy in (self.data / "copies").iterdir():
            later = copy.stat().st_mtime + 500_000_000
            os.utime(copy, (later, later))


@pytest.fixture
def installation(releases, tmp_path):
    return Installation(releases, tmp_path / "data")


def test_the_first_start_makes_the_database_and_copies_nothing(installation):
    said = installation.open("3.8.0")

    assert [(one.step, one.number, one.of) for one in said] == [
        ("release 3.5.0", 1, 3),
        ("release 3.6.0", 2, 3),
        ("release 3.8.0", 3, 3),
    ]
    assert sales_of(installation.data) == (0, ["customer", "place"])
    assert installation.copies() == []


def test_an_ordinary_day_does_nothing(installation):
    installation.open("3.5.0")
    sell(installation.data)

    assert installation.open("3.5.0") == []
    assert installation.copies() == []


def test_a_jump_of_three_versions_is_one_copy_and_their_steps_in_order(installation):
    installation.open("3.5.0")
    sell(installation.data)
    before = content(installation.data / "main.sqlite3")

    said = installation.open("4.0.0")

    assert [one.step for one in said] == ["release 3.6.0", "release 3.8.0", "release 4.0.0"]
    assert sales_of(installation.data) == (SALES, ["customer", "place", "currency"])
    assert installation.copies() == ["main_of_3.5.0_before_4.0.0.sqlite3"]
    assert content(installation.data / "copies" / installation.copies()[0]) == before
    assert not (installation.data / "updating.json").exists()


def test_a_step_that_fails_leaves_the_data_as_it_was(installation):
    installation.open("3.5.0")
    sell(installation.data)
    before = content(installation.data / "main.sqlite3")

    failed = installation.refusal("4.1.0")

    assert failed.code == FailureCode.MIGRATION_FAILED
    assert failed.restored == "main_of_3.5.0_before_4.1.0.sqlite3"
    assert "never ready" in failed.message
    assert content(installation.data / "main.sqlite3") == before
    assert not (installation.data / "updating.json").exists()
    assert installation.open("3.5.0") == []


def test_a_first_start_that_fails_leaves_nothing_for_the_next_one(installation):
    failed = installation.refusal("4.1.0")

    assert (failed.code, failed.restored) == (FailureCode.MIGRATION_FAILED, None)
    assert content(installation.data / "main.sqlite3") == ["BEGIN TRANSACTION;", "COMMIT;"]
    assert len(installation.open("4.0.0")) == 4


def test_an_older_program_does_not_open_newer_data_and_says_which_one_does(installation):
    installation.open("3.6.0")
    sell(installation.data)
    installation.open("4.0.0")
    newer = content(installation.data / "main.sqlite3")

    failed = installation.refusal("3.6.0")

    assert (failed.code, failed.needs, failed.copy_of) == (
        FailureCode.DATA_IS_NEWER,
        "4.0.0",
        "3.6.0",
    )
    assert content(installation.data / "main.sqlite3") == newer


def test_a_cut_whose_copies_somebody_deleted_empties_nothing(installation):
    """What is there is all there is: it goes on from where it was."""
    installation.open("3.5.0")
    sell(installation.data)
    installation.open("3.6.0")
    unfinished = {
        "version": "4.0.0",
        "of": "3.6.0",
        "copies": {"main.sqlite3": "main_of_3.6.0_before_4.0.0.sqlite3"},
    }
    (installation.data / "updating.json").write_text(json.dumps(unfinished))

    said = installation.open("4.0.0")

    assert [one.step for one in said] == ["release 3.8.0", "release 4.0.0"]
    assert sales_of(installation.data) == (SALES, ["customer", "place", "currency"])
    assert not (installation.data / "updating.json").exists()


def test_the_copy_of_that_day_opens_and_the_newer_data_is_set_aside(installation):
    installation.open("3.6.0")
    sell(installation.data)
    that_day = content(installation.data / "main.sqlite3")
    installation.open("4.0.0")
    sell(installation.data, first=SALES, number=5)
    newer = content(installation.data / "main.sqlite3")

    assert installation.open("3.6.0", use_copy=True) == []

    assert content(installation.data / "main.sqlite3") == that_day
    (aside,) = installation.copies("_set_aside_")
    assert content(installation.data / "copies" / aside) == newer
    assert installation.open("3.6.0") == []


def test_a_copy_of_a_version_this_program_does_not_know_is_not_offered(installation):
    installation.open("3.8.0")
    installation.open("4.0.0")

    failed = installation.refusal("3.5.0")

    assert (failed.code, failed.needs, failed.copy_of) == (
        FailureCode.DATA_IS_NEWER,
        "4.0.0",
        None,
    )
    assert (
        installation.refusal("3.5.0", use_copy=True).code == FailureCode.DATA_IS_NEWER
    ), "asked for anyway, nothing is touched"
    assert sales_of(installation.data)[1] == ["customer", "place", "currency"]


@pytest.mark.parametrize("has_a_battery", [True, False])
def test_the_last_three_copies_are_there_and_what_was_set_aside_always(
    installation, has_a_battery
):
    for version in ("3.5.0", "3.6.0", "3.8.0", "4.0.0"):
        installation.open(version)
    if not has_a_battery:
        installation.goes_back_to_the_first_day_of_its_clock()

    installation.open("3.6.0", use_copy=True)
    installation.open("4.0.0")

    assert installation.copies() == [
        "main_of_3.6.0_before_3.8.0.sqlite3",
        "main_of_3.6.0_before_4.0.0.sqlite3",
        "main_of_3.8.0_before_4.0.0.sqlite3",
    ]
    assert len(installation.copies("_set_aside_")) == 1


def test_no_copy_is_deleted_before_the_new_version_opened_the_data(installation):
    for version in ("3.5.0", "3.6.0", "3.8.0", "4.0.0"):
        installation.open(version)
    sell(installation.data)
    before = content(installation.data / "main.sqlite3")
    installation.goes_back_to_the_first_day_of_its_clock()

    installation.refusal("4.1.0")

    assert content(installation.data / "main.sqlite3") == before
    assert installation.copies() == [
        "main_of_3.5.0_before_3.6.0.sqlite3",
        "main_of_3.6.0_before_3.8.0.sqlite3",
        "main_of_3.8.0_before_4.0.0.sqlite3",
        "main_of_4.0.0_before_4.1.0.sqlite3",
    ]


def test_an_old_copy_that_somebody_has_open_stops_nothing(installation):
    """Windows deletes no file that another program reads: a backup, or a person who looks at it."""
    installation.open("3.5.0")
    installation.open("3.6.0")
    [copy] = installation.copies()
    copies = DatabaseCopies(DesktopFolders(data=installation.data))

    with (installation.data / "copies" / copy).open("rb"):
        copies.remove_old(retained=0)
    copies.remove_old(retained=0)

    assert installation.copies() == []


def test_a_file_that_an_antivirus_reads_is_replaced_once_it_ends(tmp_path):
    """It reads each one as soon as it is written, and Windows replaces none meanwhile."""
    file = tmp_path / "installation.json"
    write_whole(file, "first")
    reading = file.open()
    Timer(0.3, reading.close).start()

    write_whole(file, "second")

    assert file.read_text(encoding="utf-8") == "second"


@pytest.mark.parametrize("version", ["3.5.0", "4.0.0"])
def test_a_file_that_is_no_database_is_damaged_data(installation, version):
    (installation.data / "main.sqlite3").write_bytes(b"not a database" * 100)

    failed = installation.refusal(version)

    assert failed.code == FailureCode.DATA_IS_DAMAGED
    assert (installation.data / "main.sqlite3").read_bytes().startswith(b"not a database")


def test_a_database_with_a_broken_page_is_not_migrated(installation):
    installation.open("3.5.0")
    sell(installation.data)
    file = installation.data / "main.sqlite3"
    opened = sqlite3.connect(file)
    opened.execute("pragma wal_checkpoint(truncate)")
    opened.close()
    pages = bytearray(file.read_bytes())
    pages[5 * 4096 : 6 * 4096] = b"\xff" * 4096
    file.write_bytes(pages)

    failed = installation.refusal("4.0.0")

    assert failed.code == FailureCode.DATA_IS_DAMAGED
    assert file.read_bytes() == bytes(pages), "what is left of it was not touched"
    assert installation.copies() == []


def test_a_disk_with_no_room_for_the_copy_touches_nothing(installation, monkeypatch):
    installation.open("3.5.0")
    sell(installation.data)
    before = content(installation.data / "main.sqlite3")
    connect = sqlite3.connect

    def on_a_full_disk(file, *arguments, **options):
        opened = connect(file, *arguments, **options)
        if "copies" in str(file):
            opened.execute("pragma max_page_count = 2")
        return opened

    monkeypatch.setattr(sqlite3, "connect", on_a_full_disk)
    failed = installation.refusal("4.0.0")
    monkeypatch.undo()

    assert failed.code == FailureCode.DISK_IS_FULL
    assert content(installation.data / "main.sqlite3") == before
    assert installation.copies() == []
    assert len(installation.open("4.0.0")) == 3


def test_a_database_writes_while_it_is_read_from_its_first_day(installation):
    installation.open("3.5.0")

    opened = sqlite3.connect(installation.data / "main.sqlite3")
    assert opened.execute("pragma journal_mode").fetchone() == ("wal",)
    opened.close()


def test_what_the_last_start_left_is_remembered(installation):
    installation.open("3.5.0")

    remembered = json.loads((installation.data / "installation.json").read_text())
    assert remembered["version"] == "3.5.0"


def test_a_product_with_no_database_has_nothing_to_prepare(tmp_path):
    folders = DesktopFolders(data=tmp_path)
    said: list[Preparing] = []

    DataPreparation(folders, None, "3.5.0").prepare(said.append)

    assert said == []
    assert json.loads((tmp_path / "installation.json").read_text())["version"] == "3.5.0"
