"""The backend opened as the window opens it: another process, one line in, one JSON per line out."""

import contextlib
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from tests.entrypoints.desktop.core.runtime_stand_in import (
    EXAMPLE,
    PATIENCE,
    OpenedBackend,
    install_example,
)

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="the example's program is a script with a shebang"
)


@pytest.fixture(scope="module")
def program(tmp_path_factory):
    return install_example(tmp_path_factory.mktemp("installed") / "shop")


@pytest.fixture
def data(tmp_path):
    return tmp_path / "data"


@pytest.fixture
def opened():
    """Opens backends, and leaves none running."""
    running: list[OpenedBackend] = []

    def open_one(*arguments, **options) -> OpenedBackend:
        running.append(OpenedBackend(*arguments, **options))
        return running[-1]

    yield open_one
    for one in running:
        one.process.kill()
        one.process.wait()


def log_of(data) -> list[dict]:
    return [json.loads(line) for line in (data / "logs" / "program.log").open()]


def until(happens, seconds: float = PATIENCE) -> bool:
    """Whether it happens in time."""
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        if happens():
            return True
        time.sleep(0.05)
    return False


def children_of(process: int) -> list[int]:
    listed = subprocess.run(["pgrep", "-P", str(process)], capture_output=True, text=True)
    return [int(line) for line in listed.stdout.split()]


def is_running(process: int) -> bool:
    try:
        os.kill(process, 0)
    except ProcessLookupError:
        return False
    return True


def test_a_day_of_work_and_the_next_one(opened, program, data):
    first = opened(program, data)
    ready = first.until("ready")
    assert first.said[0] == {"state": "preparing"}
    assert first.said[1] == {"state": "preparing", "step": "sales", "number": 1, "of": 1}
    assert ready == {
        "state": "ready",
        "port": ready["port"],
        "version": "3.5.0",
        "channel": "stable",
        "download": "ask",
    }

    address = f"http://127.0.0.1:{ready['port']}"
    with httpx.Client(base_url=address, timeout=PATIENCE) as stranger:
        assert stranger.get("/api/shop/sales").status_code == 403
        assert stranger.get("/start/another").status_code == 403
        assert stranger.get("/").status_code == 200, "the screens hold no data"
        assert stranger.get("/start/k3y").status_code == 303
        sold = stranger.post("/api/shop/sales", json={"number": 1, "total": 1500})
        assert sold.status_code == 200, sold.text
        assert sold.json()["title"] == "Example Shop"
        assert stranger.post("/api/shop/weights", json={}).json() == {"grams": 250}
    code, _ = first.end()
    assert code == 0

    second = opened(program, data)
    with contextlib.closing(second.browser()) as browser:
        assert [one["total"] for one in browser.get("/api/shop/sales").json()["sales"]] == [
            1500
        ]
    assert (
        second.said[-1]["port"] == ready["port"]
    ), "what the browser stored is found by its address"
    assert len(second.said) == 2, "nothing to prepare on an ordinary day"
    assert second.end()[0] == 0


def sell_through(browser: httpx.Client, *numbers: int) -> None:
    for number in numbers:
        sold = browser.post("/api/shop/sales", json={"number": number, "total": 1500})
        assert sold.status_code == 200, sold.text


def numbers_sold(browser: httpx.Client) -> list[int]:
    return sorted(sale["number"] for sale in browser.get("/api/shop/sales").json()["sales"])


@pytest.fixture(scope="module")
def a_day(program, tmp_path_factory):
    """A shop at the end of its day, closed: a sale that is in its backup, and another one that is
    not. Where its data is, and where the backup."""
    folder = tmp_path_factory.mktemp("a day")
    disk = folder / "another disk"
    disk.mkdir()
    backend = OpenedBackend(program, folder / "data")
    try:
        with contextlib.closing(backend.browser()) as browser:
            sell_through(browser, 1)
            nowhere = browser.put("/api/shop/backups/folder", json={"folder": "/not/there"})
            assert (nowhere.status_code, nowhere.json()["reason"]) == (
                422,
                "BACKUP_FOLDER_MISSING",
            )
            browser.put("/api/shop/backups/folder", json={"folder": str(disk)})
            made = browser.post("/api/shop/backups", json={}).json()
            sell_through(browser, 2)
        assert backend.end()[0] == 0
    finally:
        backend.process.kill()
    (backup,) = made["backups"]
    assert (made["folder"], made["last"]["moment"]) == (str(disk), backup["moment"])
    return folder / "data", Path(backup["file"])


@pytest.fixture
def with_a_backup(a_day, data):
    """That day, in the data of the test: where its backup is."""
    closed, backup = a_day
    shutil.copytree(closed, data)
    return backup


def sales_in(database: Path) -> list[int]:
    """The ones in a file nothing else is beside of."""
    with contextlib.closing(sqlite3.connect(database)) as alone:
        return [number for (number,) in alone.execute("select number from sale order by 1")]


def test_once_it_is_closed_the_database_alone_has_everything(a_day, tmp_path):
    """A person copies the one file they recognise to a memory stick."""
    copied = shutil.copy(a_day[0] / "main.sqlite3", tmp_path / "on_a_memory_stick.sqlite3")

    assert sales_in(copied) == [1, 2]


def test_the_data_opens_on_another_machine(opened, program, data, a_day, with_a_backup):
    there = opened(program, data)
    with contextlib.closing(there.browser()) as browser:
        assert numbers_sold(browser) == [1, 2]
        sell_through(browser, 3)
    assert there.end()[0] == 0

    assert len(there.said) == 2, "nothing to prepare: it is an ordinary day there"
    assert sales_in(data / "main.sqlite3") == [1, 2, 3]
    assert sales_in(a_day[0] / "main.sqlite3") == [1, 2], "nothing in it said where it was"


def test_the_screens_restore_a_backup_and_the_next_start_opens_it(
    opened, program, data, with_a_backup
):
    second = opened(program, data)
    with contextlib.closing(second.browser()) as browser:
        asked = browser.post("/api/shop/backups/restore", json={"file": str(with_a_backup)})
        assert asked.status_code == 200, asked.text
        assert numbers_sold(browser) == [1, 2], "nothing changes while it is open"
    assert second.end()[0] == 0

    third = opened(program, data)
    with contextlib.closing(third.browser()) as browser:
        assert numbers_sold(browser) == [1]
        sell_through(browser, 3)
    assert third.end()[0] == 0


def test_data_that_cannot_be_read_is_told_with_the_backup_there_is(
    opened, program, data, with_a_backup
):
    database = data / "main.sqlite3"
    damaged = database.read_bytes()[:1024] + b"\xff" * (database.stat().st_size - 1024)
    database.write_bytes(damaged)

    failed = opened(program, data).until("failed")
    assert failed["code"] == "data_is_damaged"
    assert Path(failed["backup"]["file"]) == with_a_backup

    restored = opened(program, data, restore=Path(failed["backup"]["file"]))
    with contextlib.closing(restored.browser()) as browser:
        assert numbers_sold(browser) == [1]
    (replaced,) = data.glob("copies/replaced_*/main.sqlite3")
    assert replaced.read_bytes() == damaged, "somebody may still save something of it"


def test_a_file_that_is_no_backup_is_refused_and_the_data_is_as_it_was(
    opened, program, data, with_a_backup, tmp_path
):
    letter = tmp_path / "letter.zip"
    letter.write_text("a letter")

    refused = opened(program, data, restore=letter).until("failed")
    assert refused["code"] == "backup_refused"
    assert "letter.zip is not a backup" in refused["message"]

    again = opened(program, data)
    with contextlib.closing(again.browser()) as browser:
        assert numbers_sold(browser) == [1, 2]


def test_every_error_has_the_number_the_screen_shows(opened, program, data):
    backend = opened(program, data)
    with contextlib.closing(backend.browser()) as browser:
        refused = browser.post("/api/shop/sales", json={"number": 1, "total": 9_000_000})
    backend.end()

    assert refused.status_code == 500
    number = refused.json()["trace_id"]
    lines = [line for line in log_of(data) if line.get("trace_id") == number]
    assert any("more than this shop has" in json.dumps(line) for line in lines)
    assert any(line.get("http_path") == "/api/shop/sales" for line in lines)


def test_what_a_library_prints_is_not_read_as_the_contract(opened, program, data, tmp_path):
    backend = tmp_path / "backend"
    shutil.copytree(EXAMPLE / "backend", backend)
    module = backend / "shop_desktop.py"
    module.write_text(module.read_text() + '\nprint(\'{"state": "ready", "port": 1}\')\n')

    noisy = opened(install_example(tmp_path / "noisy", backend=backend), data)

    assert noisy.until("ready")["port"] != 1
    assert '"port": 1}' in noisy.end()[1]


@pytest.mark.parametrize(
    "written, expected",
    [
        (
            "shop:\n  title: Ana\n  highest_sale: a lot\n",
            "desktop.yml, line 3: shop.highest_sale",
        ),
        ("shop:\n  title: Ana\n highest_sale: 5\n", "line 3"),
        (
            "desktop:\n  updates:\n    channel: nightly\nshop:\n  title: Ana\n",
            "line 3: desktop.updates.channel",
        ),
    ],
)
def test_a_broken_settings_file_says_where_and_is_left_as_it_is(
    opened, program, data, written, expected
):
    data.mkdir()
    if "desktop:" not in written:
        written = f"{written}desktop: {{}}\n"
    (data / "desktop.yml").write_text(written)

    backend = opened(program, data)
    failed = backend.until("failed")

    assert failed["code"] == "configuration_invalid"
    assert expected in failed["message"]
    assert (data / "desktop.yml").read_text() == written
    assert backend.end()[0] == 1


def test_settings_an_update_brings_are_added_below_what_the_person_wrote(
    opened, program, data
):
    data.mkdir()
    theirs = (
        "# mine, ñandú\ndesktop:\n  updates: {download: automatic}   # it is a good line\n"
    )
    (data / "desktop.yml").write_text(theirs, encoding="utf-8")

    backend = opened(program, data)

    assert backend.until("ready")["download"] == "automatic"
    written = (data / "desktop.yml").read_text(encoding="utf-8")
    assert written.startswith(theirs)
    assert "\n# What this shop writes at the top of every receipt.\nshop:\n" in written


def test_a_program_that_does_not_load_says_so_with_a_number_and_ends(opened, data, tmp_path):
    backend = tmp_path / "backend"
    shutil.copytree(EXAMPLE / "backend", backend)
    (backend / "shop_desktop.py").write_text("import a_module_nobody_packed\n")

    broken = opened(install_example(tmp_path / "broken", backend=backend), data)
    failed = broken.until("failed")

    assert failed["code"] == "could_not_start"
    assert "a_module_nobody_packed" in failed["message"]
    assert broken.process.wait(15) == 1, "it ends by itself: nobody closed its input"
    numbered = [line for line in log_of(data) if line.get("trace_id") == failed["trace_id"]]
    assert any("a_module_nobody_packed" in line.get("exception", "") for line in numbered)


def test_a_program_always_on_is_started_again_and_ends_with_the_product(
    opened, program, data
):
    backend = opened(program, data)
    with contextlib.closing(backend.browser()) as browser:
        grams = {"grams": 250}
        assert until(lambda: browser.post("/api/shop/weights", json={}).json() == grams)
        children = children_of(backend.process.pid)
        assert len(children) == 1
        os.kill(children[0], signal.SIGKILL)
        assert browser.get("/api/shop/sales").status_code == 200, "the product goes on"
        assert until(lambda: browser.post("/api/shop/weights", json={}).json() == grams)
        again = children_of(backend.process.pid)
    assert again and again != children
    backend.end()
    assert until(lambda: not is_running(again[0]))


def test_a_backend_whose_window_was_killed_does_not_stay(opened, program, data):
    backend = opened(program, data)
    backend.until("ready")
    children = children_of(backend.process.pid)

    backend.process.send_signal(signal.SIGKILL)
    backend.process.wait()

    assert until(lambda: not any(is_running(child) for child in children))
