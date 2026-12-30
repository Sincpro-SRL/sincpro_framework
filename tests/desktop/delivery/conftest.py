"""A project of its own for each test: a copy of the example, which a test may break."""

import shutil
from pathlib import Path

import pytest

EXAMPLE = Path(__file__).parents[1] / "example"


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    """The folder of the example shop, as its developer has it."""
    left = shutil.ignore_patterns("dist", "__pycache__", "node_modules", "scale", "scale.exe")
    return Path(shutil.copytree(EXAMPLE, tmp_path / "shop", ignore=left))


def replace(file: Path, old: str, new: str) -> None:
    """Change a line of a file, which has to be there."""
    text = file.read_text(encoding="utf-8")
    assert old in text
    file.write_text(text.replace(old, new), encoding="utf-8")
