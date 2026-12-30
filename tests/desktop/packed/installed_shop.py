"""The shop installed on this machine, with what a person does in its window."""

import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver

from sincpro_framework.desktop.delivery.adapters.open_window import (
    SCREENS_ARE_OPEN,
    OpenWindow,
    home_beside,
)
from sincpro_framework.desktop.delivery.domain.tested_program import TestedProgram

OF_THE_SHOP = re.compile(r"(^|[/\\\\])(example-shop|example-shop-backend|scale)(\.exe)?$")
"""The executables of the example, by their name or with their folder. Only one of them is installed
at a time."""
AT_ONCE = signal.SIGTERM if sys.platform == "win32" else signal.SIGKILL
"""What ends a process with no time to do anything."""


def until(is_done: Callable[[], object], what: str, seconds: float = 60) -> None:
    """Wait for `is_done`, however many pages the window goes through meanwhile."""
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        try:
            if is_done():
                return
        except WebDriverException:  # from one page to the other
            pass
        time.sleep(0.05)
    raise AssertionError(f"after {seconds:.0f} s it is still not true that {what}")


class InstalledShop(OpenWindow):
    """One installation: its program, in a folder of the test, and its data beside it."""

    def __init__(self, program: Path, data_folder: Path) -> None:
        super().__init__(TestedProgram(window=program), data_folder)

    @property
    def program_folder(self) -> Path:
        """Where `backend/`, `web/` and `programs/` were installed. An AppImage has them inside of
        its one file, and nobody changes them."""
        if sys.platform == "linux":
            pytest.skip("what is inside of an AppImage is not changed")
        beside = self.tested.window.parent
        return beside.with_name("Resources") if sys.platform == "darwin" else beside

    def text(self, element: str) -> str:
        """What an element of the page says."""
        return self.driver.find_element(By.ID, element).text

    def click(self, element: str) -> None:
        self.driver.find_element(By.ID, element).click()

    def sell(self, times: int = 1) -> None:
        """Sell, and see each sale in the count."""
        until(lambda: self.text("count").isdigit(), "the sales were counted")
        for _ in range(times):
            before = int(self.text("count"))
            self.click("sell")
            until(lambda: int(self.text("count")) == before + 1, "the sale was counted")

    def ask(self, element: str) -> str:
        """Click something about the program itself; answers what it said."""
        self.driver.execute_script("document.getElementById('answer').textContent = ''")
        self.click(element)
        until(lambda: self.text("answer"), f"{element} answered")
        return self.text("answer").removeprefix(f"{element}: ")

    def choose(self, action: str) -> None:
        """Click one of the actions of the runtime's own page."""
        self.driver.find_element(By.CSS_SELECTOR, f"[data-action={action}]").click()

    @property
    def title(self) -> str:
        """The heading of the page that is open, of the screens or of the runtime."""
        return self.driver.find_element(By.TAG_NAME, "h1").text

    @property
    def actions(self) -> list[str]:
        """What the runtime's own page lets a person do."""
        buttons = self.driver.find_elements(By.CSS_SELECTOR, "[data-action]")
        return [str(button.get_attribute("data-action")) for button in buttons]

    @property
    def downloads(self) -> Path:
        """Where the person finds what they exported."""
        return home_beside(self.data_folder) / "Downloads"

    def state(self) -> dict[str, Any]:
        """What the runtime tells the screens of the program."""
        return self.driver.execute_async_script(
            "const done = arguments[0]; window.sincproDesktop.state().then(done)"
        )

    def log(self, name: str = "window") -> str:
        """What is in a file of the logs."""
        return (self.data_folder / "logs" / f"{name}.log").read_text(encoding="utf-8")

    def until_its_window_is(self, version: str) -> None:
        """Wait for the installer of Windows, which goes on once the program ended: the window is
        the first file it copies. On the other systems the program replaced itself before it ended.
        """
        if sys.platform != "win32":
            return
        asked = f"(Get-Item '{self.tested.window}').VersionInfo.ProductVersion"

        def is_there() -> bool:
            command = ["powershell", "-NoProfile", "-Command", asked]
            answered = subprocess.run(command, capture_output=True, text=True).stdout
            return answered.strip() == version

        until(is_there, f"the window of {version} was copied", 120)

    def opened_again(self, version: str, allows_failure: bool = False) -> WebDriver:
        """The program replaced itself and opened again, in a process nobody here started: wait
        for it and drive it.

        On Windows the installer opens it as the person would, so it has no WebDriver server: it is
        ended, and opened with one.
        """
        if self._process is not None:
            self._process.wait(120)
        self._process = self._driver = None

        def says(event: str) -> bool:
            _, installed, after = self.log().rpartition(f"{version} is installed")
            return bool(installed) and event in after

        until(lambda: says(f"{version} opens"), f"{version} was opened", 120)
        if sys.platform == "win32":
            until(
                lambda: says(SCREENS_ARE_OPEN) or says("the backend did not start"),
                f"{version} finished its start",
                120,
            )
            self.end_everything()
            return self.open(allows_failure)
        until(self._is_connected, "the new program can be driven")
        until(self._is_settled, "the new program opened")
        return self.driver

    def end_at_once(self, name: str) -> None:
        """End one of its parts — `example-shop`, `example-shop-backend` — with no time to do
        anything, as a system with no memory does. The window of an AppImage is two processes: what
        brought its files, and what it opened."""
        numbers = [number for number, path in self._running() if Path(path).stem == name]
        assert numbers, f"{name} does not run"
        for number in numbers:
            os.kill(number, AT_ONCE)

    def end_everything(self) -> None:
        """End all of it at once, whoever opened it, as a cut of the power would."""
        for number, _ in self._running():
            with suppress(OSError):  # it was ending already, after the one it belongs to
                os.kill(number, AT_ONCE)
        until(lambda: not self.is_running, "nothing of the program runs")
        self._process = self._driver = None

    @property
    def is_running(self) -> bool:
        """Whether something of it runs: the window, its backend or its programs."""
        return bool(self._running())

    def _running(self) -> list[tuple[int, str]]:
        """Each process of this installation, with its executable."""
        if sys.platform == "win32":
            listed = 'Get-Process | ForEach-Object { "$($_.Id) $($_.Path)" }'
            command = ["powershell", "-NoProfile", "-Command", listed]
        else:
            command = ["ps", "-axww", "-o", "pid=,command="]
        answered = subprocess.run(command, capture_output=True, text=True).stdout
        lines = [line.strip().partition(" ") for line in answered.splitlines()]
        return [(int(number), path) for number, _, path in lines if OF_THE_SHOP.search(path)]
