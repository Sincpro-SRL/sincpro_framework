"""Files that are whole or are not there, wherever the power goes."""

import os
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

if sys.platform == "darwin":
    from fcntl import F_FULLFSYNC, fcntl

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


def on_the_disk(*paths: Path) -> None:
    """Return once the content of these files, and the names of these folders, are there whatever the
    power does.

    1. Each one given to its disk. Windows opens no folder, and writes its names in order by itself.
    Final: on macOS, everything the disk was given is written. Until it is asked, it only has it.
    """
    for path in paths:
        if path.is_dir() and sys.platform == "win32":
            continue
        opened = os.open(path, os.O_RDONLY if path.is_dir() else os.O_RDWR)
        try:
            os.fsync(opened)
            if sys.platform == "darwin" and path == paths[-1]:
                with suppress(OSError):  # a disk of the network does not know how
                    fcntl(opened, F_FULLFSYNC)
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
