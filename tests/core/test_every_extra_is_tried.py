"""The suite runs with every extra installed. A test that needs a library nobody installed is
skipped, and the run is as green as if it had passed: so went the MCP's on every pull request.
"""

import tomllib
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

PROJECT = Path(__file__).parents[2] / "pyproject.toml"


def _is_installed(distribution: str) -> bool:
    try:
        version(distribution)
    except PackageNotFoundError:
        return False
    return True


def test_what_each_extra_installs_is_installed_here() -> None:
    extras = tomllib.loads(PROJECT.read_text())["tool"]["poetry"]["extras"]
    missing = sorted(
        f"{name} ({extra})"
        for extra, names in extras.items()
        for name in names
        if not _is_installed(name)
    )
    assert not missing, (
        f"the tests of {', '.join(missing)} are skipped here: add it to "
        "[tool.poetry.group.dev.dependencies]"
    )
