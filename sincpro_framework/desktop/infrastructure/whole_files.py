"""Files that are whole or are not there, wherever the power goes."""

import os
from pathlib import Path


def write_whole(path: Path, text: str) -> None:
    """The file with all of `text`: a cut while it is written leaves the one there was.

    1. Written apart, and on the disk for real before it has its name.
    Final: it takes the place of the old one in one step.
    """
    part = path.with_name(f"{path.name}.part")
    with part.open("w", encoding="utf-8") as writing:
        writing.write(text)
        writing.flush()
        os.fsync(writing.fileno())
    part.replace(path)
