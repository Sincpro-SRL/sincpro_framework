"""Files that are whole or are not there, wherever the power goes."""

import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

TIME_TO_LET_GO = 5.0
"""Seconds somebody else has to let a file go."""


def once_nobody_has_it(change: Callable[[], object]) -> None:
    """Give a file its name, or delete it, as soon as nobody else has it open.

        once_nobody_has_it(lambda: part.replace(path))

    Context: Windows refuses both while another program reads the file, and an antivirus reads each
    one as soon as it is written.
    """
    limit = time.monotonic() + TIME_TO_LET_GO
    while True:
        try:
            change()
            return
        except PermissionError:
            if sys.platform != "win32" or time.monotonic() > limit:
                raise
        time.sleep(0.05)


def on_the_disk(path: Path) -> None:
    """Return once the content of a file, or the names of a folder, are there whatever the power does.

    Context: Windows opens no folder, and writes its names in order by itself.
    """
    if path.is_dir() and sys.platform == "win32":
        return
    opened = os.open(path, os.O_RDONLY if path.is_dir() else os.O_RDWR)
    try:
        os.fsync(opened)
    finally:
        os.close(opened)


def write_whole(path: Path, text: str) -> None:
    """The file with all of `text`: a cut while it is written leaves the one there was.

    1. Written apart, and on the disk for real before it has its name.
    2. It takes the place of the old one in one step.
    Final: that step is on the disk too, so what is done after it never finds the file of before.
    """
    part = path.with_name(f"{path.name}.part")
    part.write_text(text, encoding="utf-8")
    on_the_disk(part)
    once_nobody_has_it(lambda: part.replace(path))
    on_the_disk(path.parent)
