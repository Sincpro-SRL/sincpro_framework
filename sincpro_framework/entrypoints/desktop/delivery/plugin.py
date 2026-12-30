"""The pytest plugin of a desktop product: its real window, driven with Selenium.

    # tests/conftest.py
    pytest_plugins = ["sincpro_framework.entrypoints.desktop.delivery.plugin"]

    # tests/desktop/test_sales.py
    def test_a_sale_is_there_the_next_day(desktop):
        desktop.open().find_element(By.ID, "sell").click()
        desktop.close()

        assert desktop.open().find_element(By.ID, "count").text == "1"

`python -m sincpro_framework.entrypoints.desktop test` gives them the packed program; a plain `pytest` skips
them. One that fails says what the program wrote in its logs, and names the folder where they are
with its data and the picture of the window.
"""

import os
from collections.abc import Generator, Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest

from sincpro_framework.entrypoints.desktop.delivery.domain.tested_program import (
    TESTED_PROGRAM,
    TestedProgram,
)

FAILED = pytest.StashKey[bool]()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item) -> Generator[None, Any, Any]:
    """Remember whether the test failed, for the fixture that ends after it."""
    report = yield
    if report.when == "call":
        item.stash[FAILED] = report.failed
    return report


@pytest.fixture
def desktop(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Any]:
    """The product as it is delivered, closed: `open()` opens it, on a data folder of the test."""
    given = os.environ.get(TESTED_PROGRAM)
    if given is None:
        pytest.skip(
            "it needs the packed program: python -m sincpro_framework.entrypoints.desktop test"
        )
    from sincpro_framework.entrypoints.desktop.delivery.adapters.open_window import OpenWindow
    from sincpro_framework.entrypoints.desktop.delivery.infrastructure.open_program import (
        logs_of,
    )

    window = OpenWindow(TestedProgram.model_validate_json(given), tmp_path / "data")
    yield window
    if request.node.stash.get(FAILED, False):
        said = f"see {tmp_path}\n{logs_of(window.data_folder)}"
        request.node.add_report_section("teardown", "desktop", said)
        with suppress(Exception):  # it is closed, or it ended by itself: there is no picture
            window.driver.save_screenshot(str(tmp_path / "window.png"))
    window.close()
