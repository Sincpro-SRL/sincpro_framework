"""Files that are whole or are not there, wherever the power goes."""

import os
import sys
from pathlib import Path


def write_whole(path: Path, text: str) -> None:
    """The file with all of `text`: a cut while it is written leaves the one there was.

    1. Written apart, and on the disk for real before it has its name.
    2. It takes the place of the old one in one step.
    Final: that step is on the disk too, so what is done after it never finds the file of before.
    """
    part = path.with_name(f"{path.name}.part")
    with part.open("w", encoding="utf-8") as writing:
        writing.write(text)
        writing.flush()
        os.fsync(writing.fileno())
    part.replace(path)
    if (
        sys.platform != "win32"
    ):  # Windows opens no folder, and writes its names in order by itself
        folder = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
