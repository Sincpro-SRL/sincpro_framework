import os
import sys
from pathlib import Path

import pytest

from tests.desktop.core.shop import write_releases

STARTED_AS_PROCESSES = ("test_power_cuts.py", "test_starting.py")
"""They open the backend as the window does, once and again: the slowest of the fast tests."""


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """The suite of always runs on every Python, and these only on the newest one. `make test-desktop`
    runs them on any."""
    if sys.version_info >= (3, 14) or "SINCPRO_DESKTOP_EVERY_CUT" in os.environ:
        return
    once = pytest.mark.skip(
        reason="it runs on Python 3.14, and on any with `make test-desktop`"
    )
    for item in items:
        if (
            item.path.parent == Path(__file__).parent
            and item.path.name in STARTED_AS_PROCESSES
        ):
            item.add_marker(once)


@pytest.fixture(scope="session")
def releases(tmp_path_factory):
    """The migrations of every release of the shop, as the steps their developers wrote."""
    folder = tmp_path_factory.mktemp("releases")
    write_releases(folder)
    return folder
