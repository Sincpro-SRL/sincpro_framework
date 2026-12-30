"""The backups of a customer: everything they saved, in one file on another disk, and the program that
opens with one of them."""

import json
import os
import shutil
import sqlite3
import sys
import time
import zipfile
from contextlib import suppress
from datetime import datetime, timedelta
from pathlib import Path
from threading import Thread
from types import SimpleNamespace

import pytest
import time_machine

from sincpro_framework.entrypoints.desktop import desktop_backups
from sincpro_framework.entrypoints.desktop.core.domain import exceptions
from sincpro_framework.entrypoints.desktop.core.domain.backup import BackupFacts
from sincpro_framework.entrypoints.desktop.core.domain.folders import DesktopFolders
from sincpro_framework.entrypoints.desktop.core.domain.installation import (
    Installation,
    ProgramFacts,
)
from sincpro_framework.entrypoints.desktop.core.services import backups
from sincpro_framework.entrypoints.desktop.core.services.backups import (
    DesktopBackups,
    RegularBackups,
)
from sincpro_framework.entrypoints.desktop.core.services.installation import (
    prepare_installation,
)

SHOP = "com.example.shop"
NOON = datetime(2026, 12, 30, 12).astimezone()


@pytest.fixture(autouse=True)
def environment_of_its_own(monkeypatch):
    """A start writes what it is in the environment: here it goes away with the test."""
    for variable in ("APP_RELEASE", "SINCPRO_DESKTOP_DATA_FOLDER", "SINCPRO_DESKTOP_FACTS"):
        monkeypatch.setenv(variable, "")
        monkeypatch.delenv(variable)


class Machine:
    """A computer with the program: its data folder, its backups, and what a start does."""

    def __init__(self, data: Path, version: str = "4.0.0") -> None:
        self.data, self.version = data, version
        self.folders = DesktopFolders(data=data)
        self.backups = DesktopBackups(self.folders, SHOP, version)
        self.starts()

    def starts(self, restore: Path | None = None) -> None:
        """What is done before a module of the project is loaded."""
        prepare_installation(
            Installation(
                facts=ProgramFacts(
                    name="Shop", identifier=SHOP, version=self.version, backend="shop:shop"
                ),
                data_folder=self.data,
                restore=restore,
            )
        )

    def sells(self, *sales: str) -> None:
        with sqlite3.connect(self.data / "main.sqlite3") as opened:
            opened.execute("pragma journal_mode = wal")
            opened.execute("create table if not exists sale (name text)")
            opened.executemany("insert into sale values (?)", [(sale,) for sale in sales])
        opened.close()

    def sales(self, folder: Path | None = None) -> list[str]:
        opened = sqlite3.connect((folder or self.data) / "main.sqlite3")
        try:
            return [name for (name,) in opened.execute("select name from sale")]
        finally:
            opened.close()

    def everything(self) -> dict[str, bytes]:
        """Each file there is, but the log and what the program remembers."""
        return {
            path.relative_to(self.data).as_posix(): path.read_bytes()
            for path in sorted(self.data.rglob("*"))
            if path.is_file() and path.name != "installation.json"
        }


@pytest.fixture
def disk(tmp_path):
    """Another disk, as the person sees it."""
    folder = tmp_path / "A disk of Peña"
    folder.mkdir()
    return folder


@pytest.fixture
def till(tmp_path, disk):
    machine = Machine(tmp_path / "till")
    machine.sells("bread", "milk")
    machine.backups.use_folder(disk)
    return machine


@pytest.fixture
def said(monkeypatch):
    """What is warned of in the log."""
    warnings: list[str] = []
    monkeypatch.setattr(
        backups, "logger", SimpleNamespace(warning=warnings.append, info=print)
    )
    return warnings


def names_in(folder: Path) -> list[str]:
    return sorted(file.name for file in folder.iterdir())


def test_a_backup_has_everything_the_customer_saved_and_nothing_of_the_machine(till, disk):
    (till.data / "photos" / "of bread").mkdir(parents=True)
    (till.data / "photos" / "of bread" / "piña.jpg").write_bytes(b"photo")
    for of_the_machine in ("copies", "packages", "browser", "logs"):
        (till.data / of_the_machine).mkdir()
        (till.data / of_the_machine / "file").write_text("not of a backup")
    selling = sqlite3.connect(till.data / "main.sqlite3")
    selling.execute("insert into sale values ('sold a moment ago')")
    selling.commit()
    selling.execute("insert into sale values ('being sold')")

    made = till.backups.make()

    selling.close()
    assert made.file.parent == disk and names_in(disk) == [made.file.name]
    with zipfile.ZipFile(made.file) as backup:
        assert sorted(name for name in backup.namelist() if not name.endswith("/")) == [
            "backup.json",
            "data/desktop.yml",
            "data/main.sqlite3",
            "data/photos/of bread/piña.jpg",
        ]
        backup.extractall(disk / "opened")
    assert till.sales(disk / "opened" / "data") == ["bread", "milk", "sold a moment ago"]
    said = json.loads((disk / "opened" / "backup.json").read_text())
    assert (said["identifier"], said["version"]) == (SHOP, "4.0.0")
    assert not list(till.data.glob("*.part*"))


def test_the_name_of_a_backup_says_everything_a_person_needs_to_choose_one(till):
    with time_machine.travel(NOON):
        made = till.backups.make()

    assert made.file.name == f"{SHOP} 4.0.0 {made.machine} 2026-12-30 120000.zip"
    assert till.backups.made() == [made]
    assert till.backups.last == BackupFacts(
        identifier=SHOP, version="4.0.0", machine=made.machine, moment=NOON
    )
    assert made.size == made.file.stat().st_size


def test_what_a_person_can_do_about_a_folder_is_said(till, disk, tmp_path):
    with pytest.raises(exceptions.BackupFolderMissing, match="is its disk connected"):
        till.backups.use_folder(tmp_path / "not there")
    with pytest.raises(exceptions.BackupRefused, match="the data itself"):
        till.backups.use_folder(till.data)
    assert till.backups.folder == disk

    shutil.rmtree(disk)
    with pytest.raises(exceptions.BackupFolderMissing, match="is its disk connected"):
        till.backups.make()
    assert till.backups.made() == []

    till.backups.use_folder(None)
    with pytest.raises(exceptions.BackupFolderMissing, match="nobody chose"):
        till.backups.make()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no folder of only reading")
def test_a_folder_where_nothing_can_be_written_is_refused_when_it_is_chosen(till, tmp_path):
    closed = tmp_path / "closed"
    closed.mkdir(mode=0o500)
    if os.access(closed, os.W_OK):
        pytest.skip("nothing is closed for the administrator")

    with pytest.raises(exceptions.BackupRefused, match="nothing can be written"):
        till.backups.use_folder(closed)


def test_the_last_ones_of_each_installation_stay(till, disk, tmp_path):
    other = Machine(tmp_path / "other till")
    other.backups.use_folder(disk)
    moments = [NOON + timedelta(hours=4 * number) for number in range(6)]
    with time_machine.travel(moments[0]):
        of_the_other = other.backups.make()
    (disk / "photos of my holidays.zip").write_text("not ours")
    till.backups.retained = 4

    for moment in moments:
        with time_machine.travel(moment):
            till.backups.make()

    stay = [
        backup for backup in till.backups.made() if backup.machine != of_the_other.machine
    ]
    assert [backup.moment for backup in stay] == list(reversed(moments[2:]))
    assert of_the_other.file.exists()
    assert (disk / "photos of my holidays.zip").exists()


def test_one_made_with_the_clock_of_years_ago_is_not_an_old_one(till):
    till.backups.retained = 2
    for day in range(3):
        with time_machine.travel(NOON + timedelta(days=day)):
            till.backups.make()

    with time_machine.travel(datetime(2019, 1, 1, 8).astimezone()):
        made = till.backups.make()

    assert made.file.exists()
    assert till.backups.last is not None and till.backups.last.moment == made.moment


def test_a_database_that_is_damaged_takes_the_place_of_no_good_backup(till, disk):
    with time_machine.travel(NOON):
        good = till.backups.make()
    database = till.data / "main.sqlite3"
    database.write_bytes(database.read_bytes()[:4096] + b"\xff" * 8192)

    with pytest.raises(exceptions.BackupRefused, match="main.sqlite3"):
        till.backups.make()

    assert names_in(disk) == [good.file.name]
    assert till.backups.last is not None and till.backups.last.moment == NOON


def test_what_a_cut_left_half_written_goes_with_the_next_one(till, disk):
    machine = till.backups.make().machine
    half = disk / f"{SHOP} 4.0.0 {machine} 2026-12-29 120000.zip.part"
    half.write_bytes(b"half")
    (till.data / "backup.part").write_bytes(b"half")

    till.backups.make()

    assert not half.exists()
    assert not (till.data / "backup.part").exists()


def test_a_restored_backup_is_the_data_of_the_next_start(till, disk):
    till.version = "4.0.0"
    made = till.backups.make()
    till.sells("sold after the backup")
    (till.data / "note.txt").write_text("written after the backup")
    before = till.everything()

    till.backups.restore(made.file)
    waiting = {
        name: content
        for name, content in till.everything().items()
        if not name.startswith("restoring_")
    }
    assert waiting == before, "nothing changes while the program is open"
    till.starts()

    assert till.sales() == ["bread", "milk"]
    assert not (till.data / "note.txt").exists()
    (replaced,) = (till.data / "copies").glob("replaced_*")
    assert till.sales(replaced) == ["bread", "milk", "sold after the backup"]
    assert (replaced / "note.txt").read_text() == "written after the backup"
    assert sorted(path.name for path in till.data.iterdir()) == [
        "copies",
        "desktop.yml",
        "installation.json",
        "main.sqlite3",
    ]
    till.starts()
    assert till.sales() == ["bread", "milk"], "it is restored once"


def test_what_was_committed_and_not_yet_in_the_database_is_set_aside_with_it(till):
    made = till.backups.make()
    # What a program that was killed leaves: its last sales are only in the write-ahead log.
    selling = sqlite3.connect(till.data / "main.sqlite3")
    selling.execute("pragma wal_autocheckpoint = 0")
    selling.execute("insert into sale values ('the last sale')")
    selling.commit()
    killed = till.data.parent / "killed"
    shutil.copytree(till.data, killed)
    selling.close()
    machine = Machine(killed)
    assert (killed / "main.sqlite3-wal").stat().st_size

    machine.starts(restore=made.file)

    assert machine.sales() == ["bread", "milk"]
    (replaced,) = (killed / "copies").glob("replaced_*")
    assert machine.sales(replaced) == ["bread", "milk", "the last sale"]


def test_another_computer_opens_the_backup_of_the_one_that_broke(till, disk, tmp_path):
    (till.data / "desktop.yml").write_text("shop:\n  title: The shop of Ana\n")
    till.backups.make()
    shutil.rmtree(till.data)

    new = Machine(tmp_path / "new computer", version="4.1.0")
    new.backups.use_folder(disk)
    (found,) = new.backups.made()
    new.starts(restore=found.file)

    assert new.sales() == ["bread", "milk"]
    assert "The shop of Ana" in new.folders.settings.read_text()
    assert "updates:" in new.folders.settings.read_text(), "and what this version added"
    assert new.backups.folder == disk
    remembered = json.loads((new.data / "installation.json").read_text())
    assert remembered["version"] == "4.0.0", "the steps from there are still to be run"
    with time_machine.travel(NOON + timedelta(days=30)):
        assert new.backups.make().machine != found.machine
    assert found.file.exists(), "what another installation made is not this one's to delete"


def test_the_one_asked_last_is_the_one_that_is_restored(till):
    first = till.backups.make()
    till.sells("eggs")
    with time_machine.travel(datetime.now() + timedelta(hours=1)):
        second = till.backups.make()

    till.backups.restore(second.file)
    till.backups.restore(first.file)
    till.starts()

    assert till.sales() == ["bread", "milk"]


def test_a_backup_with_nothing_in_it_is_a_program_with_nothing(till, disk, tmp_path):
    (tmp_path / "new").mkdir()
    nobody_opened = DesktopBackups(DesktopFolders(data=tmp_path / "new"), SHOP, "4.0.0")
    nobody_opened.use_folder(disk)

    till.starts(restore=nobody_opened.make().file)

    assert names_in(till.data) == ["copies", "desktop.yml", "installation.json"]


def test_a_file_that_is_not_a_backup_of_this_program_changes_nothing(till, disk, tmp_path):
    made = till.backups.make()
    of_another = tmp_path / "of another.zip"
    with zipfile.ZipFile(made.file) as backup, zipfile.ZipFile(of_another, "w") as other:
        for name in backup.namelist():
            other.writestr(
                name, backup.read(name).replace(SHOP.encode(), b"com.example.bank")
            )
    half = tmp_path / "half.zip"
    half.write_bytes(made.file.read_bytes()[: made.size // 2])
    letter = tmp_path / "letter.zip"
    letter.write_text("a letter")
    before = till.everything()

    for file in (of_another, half, letter, tmp_path / "not there.zip"):
        with pytest.raises(exceptions.NotABackup):
            till.backups.restore(file)

    assert till.everything() == before


def test_with_any_byte_broken_it_is_refused_or_it_is_whole(till, tmp_path):
    """Python reads a damaged zip until where it can, and says nothing of what comes after."""

    def files_that_wait() -> dict[str, bytes]:
        return {
            name.partition("/")[2]: content
            for name, content in till.everything().items()
            if name.startswith("restoring_")
        }

    made, broken = till.backups.make(), tmp_path / "broken.zip"
    till.backups.restore(made.file)
    files, written = files_that_wait(), made.file.read_bytes()

    for place, byte in enumerate(written):
        broken.write_bytes(written[:place] + bytes([byte ^ 0xFF]) + written[place + 1 :])
        with suppress(exceptions.NotABackup):
            till.backups.restore(broken)
        assert files_that_wait() == files, f"the byte {place} of {made.size}"


def test_a_backup_of_a_later_version_is_refused(till, tmp_path):
    made = till.backups.make()
    earlier = Machine(tmp_path / "earlier", version="3.5.0")
    before = earlier.everything()

    with pytest.raises(exceptions.BackupIsNewer, match=r"4\.0\.0"):
        earlier.backups.restore(made.file)

    assert earlier.everything() == before


def test_a_backup_is_made_every_few_hours_while_the_program_is_open(till, disk):
    with time_machine.travel(NOON) as clock:
        regular = RegularBackups(till.backups, timedelta(hours=4))
        regular.make_if_due()
        assert [backup.moment for backup in till.backups.made()] == [NOON]
        clock.shift(timedelta(hours=3, minutes=59))
        regular.make_if_due()
        assert [backup.moment for backup in till.backups.made()] == [NOON]
        clock.shift(timedelta(minutes=1))
        regular.make_if_due()

    later = NOON + timedelta(hours=4)
    assert [backup.moment for backup in till.backups.made()] == [later, NOON]


def test_the_first_look_is_after_the_program_opened(till, disk):
    regular = RegularBackups(
        till.backups, timedelta(hours=4), between_looks=timedelta(milliseconds=300)
    )
    looking = Thread(target=regular.run)
    looking.start()
    assert names_in(disk) == []

    limit = time.monotonic() + 10
    while till.backups.last is None and time.monotonic() < limit:
        time.sleep(0.05)
    regular.stop()
    looking.join(timeout=10)

    assert len(names_in(disk)) == 1 and not looking.is_alive()


def test_a_clock_that_was_wrong_stops_no_backup(till):
    with time_machine.travel(datetime(2035, 1, 1).astimezone()):
        till.backups.make()

    with time_machine.travel(NOON):
        RegularBackups(till.backups, timedelta(hours=4)).make_if_due()

    assert till.backups.last is not None
    assert till.backups.last.moment == NOON


def test_a_disk_that_is_not_connected_is_said_once_and_tried_again(till, disk, said):
    away = disk.with_name("away")
    disk.rename(away)
    regular = RegularBackups(till.backups, timedelta(hours=4))
    for _ in range(3):
        regular.make_if_due()
    assert len(said) == 1 and "is its disk connected" in said[0]

    away.rename(disk)
    regular.make_if_due()

    assert len(names_in(disk)) == 1


def test_with_no_folder_there_are_no_backups(till, disk):
    till.backups.use_folder(None)
    RegularBackups(till.backups, timedelta(hours=4)).make_if_due()

    assert names_in(disk) == []
    assert till.backups.last is None


def test_a_project_asks_for_its_backups_from_any_module(till, monkeypatch):
    assert desktop_backups().folder == till.backups.folder
    assert desktop_backups().make().identifier == SHOP

    # Outside of a start: a test of the project, with a folder of its own.
    monkeypatch.delenv("SINCPRO_DESKTOP_FACTS")
    made = desktop_backups().make()
    assert (made.identifier, made.version) == (till.data.name, "0.0.0")
