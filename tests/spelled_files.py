"""Files looked for with the very spelling they are named by.

The disk of a Mac answers `Repository.py` where only `repository.py` is, and the server that runs the
tests does not: a name written wrong would pass on one and fail on the other.
"""

from functools import cache
from pathlib import Path


@cache
def _held_by(folder: Path) -> frozenset[str]:
    return frozenset(one.name for one in folder.iterdir()) if folder.is_dir() else frozenset()


def is_there_as_written(path: Path, root: Path) -> bool:
    """Whether a file or a folder is there, and each folder above it up to `root`, spelled as named.

    is_there_as_written(root / "docs" / "README.md", root)   ->  True
    is_there_as_written(root / "docs" / "readme.md", root)   ->  False, on a Mac too
    """
    return path == root or (
        path.name in _held_by(path.parent) and is_there_as_written(path.parent, root)
    )
