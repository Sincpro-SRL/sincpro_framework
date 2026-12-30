"""A start ended at each point where it touches the disk, and the one that comes after it.

    python -m tests.entrypoints.desktop.core.cut_at_every_point <releases> <folder> <scenario>
        ->  {"points": 96, "cut": 96, "wrong": []}

A point is a file opened to write, renamed or removed, a database opened, and a statement that
writes. The process is killed there, as when the power goes: nothing of it runs afterwards.

The suite of the framework cuts a few of them, spread over the whole start. `make test-desktop` cuts
each one, for what it says is of every point: it sets SINCPRO_DESKTOP_EVERY_CUT. A start is a fork of
this process, which has already imported everything, and hundreds take seconds; on Windows, which has
no fork, each one is a new Python, and there are some twenty.
"""

import json
import os
import shutil
import sqlite3
import sys
from collections.abc import Callable
from multiprocessing import get_context
from multiprocessing.connection import Connection
from pathlib import Path
from sqlite3 import dbapi2
from typing import Any

from sincpro_framework.entrypoints.desktop.core.domain import exceptions
from sincpro_framework.entrypoints.desktop.core.domain.folders import DesktopFolders
from sincpro_framework.entrypoints.desktop.core.domain.installation import (
    Installation,
    ProgramFacts,
)
from sincpro_framework.entrypoints.desktop.core.services.backups import DesktopBackups
from sincpro_framework.entrypoints.desktop.core.services.data_preparation import (
    DataPreparation,
)
from sincpro_framework.entrypoints.desktop.core.services.installation import (
    prepare_installation,
)
from tests.entrypoints.desktop.core.shop import SALES, ShopRelease, sales_of, sell

ON_THE_DISK = {"os.rename", "os.remove", "os.mkdir", "sqlite3.connect"}
READS = ("SELECT", "PRAGMA", "BEGIN")
SHOP = "com.example.shop"
KILLED = 9
"""How a process ends with no time to do anything: the signal, and the code Windows gives to it."""
HAS_FORK = hasattr(os, "fork")
IS_THE_CHECK_OF_THE_DESKTOP = "SINCPRO_DESKTOP_EVERY_CUT" in os.environ
CUTS_EACH_POINT = HAS_FORK and IS_THE_CHECK_OF_THE_DESKTOP
SOME = 20 if IS_THE_CHECK_OF_THE_DESKTOP else 5


class Points:
    """Counts the points of a start, and ends the process at the one it was told."""

    def __init__(self, end_at: int | None = None) -> None:
        self.passed, self.end_at = 0, end_at

    def passes(self) -> None:
        self.passed += 1
        if self.passed == self.end_at:
            os.kill(os.getpid(), KILLED)

    def heard(self, event: str, arguments: tuple) -> None:
        to_write = os.O_WRONLY | os.O_RDWR
        writes = event == "open" and arguments[2] is not None and arguments[2] & to_write
        if event in ON_THE_DISK or writes:
            self.passes()

    def stated(self, statement: str) -> None:
        if not statement.lstrip("- ").upper().startswith(READS):
            self.passes()

    def listen(self) -> None:
        """To what this process does from here on: a database tells its statements itself."""
        sys.addaudithook(self.heard)
        connect = dbapi2.connect

        def connected(*arguments, **options):
            opened = connect(*arguments, **options)
            opened.set_trace_callback(self.stated)
            return opened

        sqlite3.connect = dbapi2.connect = connected


def _answer(answers: Connection, work: Callable[..., Any], arguments: tuple) -> None:
    answers.send(work(*arguments))


def in_a_process(work: Callable[..., Any], *arguments: Any) -> tuple[bool, Any]:
    """`work` in a process of its own: whether it was killed, and what it answered if it was not."""
    fork_or_spawn = get_context("fork") if HAS_FORK else get_context("spawn")
    answers, writing = fork_or_spawn.Pipe(duplex=False)
    child = fork_or_spawn.Process(target=_answer, args=(writing, work, arguments))
    child.start()
    writing.close()
    with answers:
        try:
            answer = answers.recv()
        except EOFError:  # it ended before it answered
            answer = None
    child.join()
    return abs(child.exitcode or 0) == KILLED, answer


def start(
    releases: Path, data: Path, version: str, use_copy: bool, end_at: int | None = None
):
    """One start of `version`, in a process that does nothing else: the points it passed, and how it
    ended."""
    points = Points(end_at)
    shop = ShopRelease(version, releases, data)
    facts = ProgramFacts(name="Shop", identifier=SHOP, version=version, backend="shop:shop")
    points.listen()
    try:
        prepare_installation(Installation(facts=facts, data_folder=data))
        DataPreparation(shop.folders, shop.migrations, version).prepare(
            lambda state: None, use_copy
        )
    except exceptions.StartRefused as refused:
        return points.passed, refused.failed.code
    return points.passed, "opened"


def what_is_there(releases: Path, data: Path, version: str) -> dict:
    """The next start of `version`, with nothing cut, and the data it leaves."""
    _, ended = start(releases, data, version, use_copy=False)
    try:
        count, columns = sales_of(data)
    except sqlite3.Error as error:
        return {"ended": ended, "unreadable": str(error)}
    opened = sqlite3.connect(data / "main.sqlite3")
    filled = all(
        {*row[1:]} == {f"x{row[0]}"}
        for row in opened.execute(
            f"select number, {', '.join(columns) or 'number'} from sale"
        )
        if columns
    )
    whole = opened.execute("pragma integrity_check").fetchone() == ("ok",)
    opened.close()
    return {
        "ended": ended,
        "sales": count,
        "columns": columns,
        "filled": filled,
        "whole": whole,
        "unfinished": [
            file.name
            for file in data.iterdir()
            if file.name.startswith(("updating", "rest", "note")) and file.suffix != ".part"
        ],
        "aside": [
            sales_of(folder)[0]
            for folder in data.glob("copies/replaced_*")
            if (folder / "note.txt").exists()
        ],
    }


def ask_for_a_backup(base: Path) -> None:
    """A backup with the sales of a day, another day of sales, and the first one asked again."""
    disk = base.with_name("disk")
    disk.mkdir()
    backups = DesktopBackups(DesktopFolders(data=base), SHOP, "4.0.0")
    backups.use_folder(disk)
    made = backups.make()
    sell(base, first=SALES)
    (base / "note.txt").write_text("written after the backup")
    backups.restore(made.file)


def prepare_base(releases: Path, base: Path, scenario: str) -> None:
    """The installation the scenario starts from, each start in a process of its own."""
    if scenario == "first":
        return
    in_a_process(start, releases, base, "3.5.0", False)
    in_a_process(sell, base)
    if scenario == "back":
        in_a_process(start, releases, base, "4.0.0", False)
    if scenario == "restore":
        in_a_process(ask_for_a_backup, base)


def main(releases: Path, folder: Path, scenario: str) -> dict:
    """Each point of the start of `scenario`, cut; what is wrong after the next one.

    first     nothing yet, opened by 4.0.0
    update    sales of 3.5.0, opened by 4.0.0
    back      sales of 4.0.0, and 3.5.0 opening the copy of that day
    restore   sales of two days, and 4.0.0 opening the backup of the first

    This process opens no database: on macOS, SQLite does not survive the fork of one that did.
    """
    base = folder / "base"
    base.mkdir(parents=True)
    prepare_base(releases, base, scenario)
    version, use_copy = ("3.5.0", True) if scenario == "back" else ("4.0.0", False)

    def opened(end_at: int | None) -> tuple[bool, Any, dict]:
        """A start, whole or cut, and what the next one finds."""
        data = folder / f"cut_{end_at}"
        shutil.copytree(base, data)
        killed, answer = in_a_process(start, releases, data, version, use_copy, end_at)
        _, there = in_a_process(what_is_there, releases, data, version)
        # Something of Windows may still be reading what the killed one wrote.
        shutil.rmtree(data, ignore_errors=True)
        return killed, answer, there

    _, (points, _), whole = opened(end_at=None)
    right = [whole]
    if scenario == "back":
        # Cut before the copy took its place, the newer data is what there is.
        right.append(
            {
                **whole,
                "ended": "data_is_newer",
                "columns": ["customer", "place", "currency"],
            }
        )
    cuts = range(1, points + 1, 1 if CUTS_EACH_POINT else max(1, points // SOME))
    wrong = []
    for point in cuts:
        killed, _, there = opened(end_at=point)
        if not killed or there not in right:
            wrong.append([point, killed, there])
    return {"points": points, "cut": len(cuts), "whole": whole, "wrong": wrong}


if __name__ == "__main__":
    answered = main(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
    print(json.dumps(answered))
