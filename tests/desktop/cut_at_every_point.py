"""A start ended at each point where it touches the disk, and the one that comes after it.

    python -m tests.desktop.cut_at_every_point <releases> <folder> <scenario>
        ->  {"points": 96, "wrong": []}

A point is a file opened to write, renamed or removed, a database opened, and a statement that
writes. The process is killed there, as when the power goes: nothing of it runs afterwards. Each one
is a fork of this process, which has already imported everything: hundreds of starts take seconds.
"""

import json
import os
import shutil
import signal
import sqlite3
import sys
import traceback
from collections.abc import Callable
from pathlib import Path
from sqlite3 import dbapi2

from sincpro_framework.desktop.domain import exceptions
from sincpro_framework.desktop.services.data_preparation import DataPreparation
from tests.desktop.shop import ShopRelease, sales_of, sell

ON_THE_DISK = {"os.rename", "os.remove", "os.mkdir", "sqlite3.connect"}
READS = ("SELECT", "PRAGMA", "BEGIN")


class Points:
    """Counts the points of a start, and ends the process at the one it was told."""

    def __init__(self, end_at: int | None = None) -> None:
        self.passed, self.end_at = 0, end_at

    def passes(self) -> None:
        self.passed += 1
        if self.passed == self.end_at:
            os.kill(os.getpid(), signal.SIGKILL)

    def heard(self, event: str, arguments: tuple) -> None:
        writes = event == "open" and arguments[2] is not None and arguments[2] & os.O_ACCMODE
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


def in_a_process(work: Callable[[], object]) -> tuple[int, str]:
    """`work` in a fork of this process: how it ended, and what it answered."""
    reading, writing = os.pipe()
    child = os.fork()
    if child == 0:
        try:
            os.write(writing, json.dumps(work()).encode())
            os._exit(0)
        except BaseException:
            traceback.print_exc()
            os._exit(1)
    os.close(writing)
    with os.fdopen(reading) as answers:
        answer = answers.read()
    return os.waitpid(child, 0)[1], answer


def start(
    releases: Path, data: Path, version: str, use_copy: bool, end_at: int | None = None
):
    """One start of `version`, in a process that does nothing else: the points it passed, and how it
    ended."""
    points = Points(end_at)
    shop = ShopRelease(version, releases, data)
    points.listen()
    try:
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
        "unfinished": (data / "updating.json").exists(),
    }


def prepare_base(releases: Path, base: Path, scenario: str) -> None:
    """The installation the scenario starts from, each start in a process of its own."""
    if scenario == "first":
        return
    in_a_process(lambda: start(releases, base, "3.5.0", False))
    in_a_process(lambda: sell(base))
    if scenario == "back":
        in_a_process(lambda: start(releases, base, "4.0.0", False))


def main(releases: Path, folder: Path, scenario: str) -> dict:
    """Each point of the start of `scenario`, cut; what is wrong after the next one.

    first     nothing yet, opened by 4.0.0
    update    sales of 3.5.0, opened by 4.0.0
    back      sales of 4.0.0, and 3.5.0 opening the copy of that day

    This process opens no database: on macOS, SQLite does not survive the fork of one that did.
    """
    base = folder / "base"
    base.mkdir(parents=True)
    prepare_base(releases, base, scenario)
    version, use_copy = ("3.5.0", True) if scenario == "back" else ("4.0.0", False)

    def cut_at(point: int | None) -> tuple[int, dict]:
        data = folder / f"cut_{point}"
        shutil.copytree(base, data)
        killed, answer = in_a_process(lambda: start(releases, data, version, use_copy, point))
        points = json.loads(answer)[0] if answer else 0
        _, answer = in_a_process(lambda: what_is_there(releases, data, version))
        shutil.rmtree(data)
        return points if point is None else killed, json.loads(answer)

    points, whole = cut_at(None)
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
    wrong = []
    for point in range(1, points + 1):
        killed, there = cut_at(point)
        if killed != signal.SIGKILL or there not in right:
            wrong.append([point, killed, there])
    return {"points": points, "whole": whole, "wrong": wrong}


if __name__ == "__main__":
    answered = main(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
    print(json.dumps(answered))
