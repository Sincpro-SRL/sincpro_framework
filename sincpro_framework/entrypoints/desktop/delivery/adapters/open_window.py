"""The window of a product, driven by a test: opened, and closed as a person does."""

import re
import socket
from pathlib import Path

from sincpro_framework.entrypoints.desktop.delivery.domain import exceptions
from sincpro_framework.entrypoints.desktop.delivery.domain.tested_program import TestedProgram
from sincpro_framework.entrypoints.desktop.delivery.infrastructure.open_program import (
    OpenProgram,
    logs_of,
)

try:
    from selenium.common.exceptions import WebDriverException
    from selenium.webdriver import Remote
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.options import ArgOptions
    from selenium.webdriver.remote.client_config import ClientConfig
    from selenium.webdriver.remote.remote_connection import RemoteConnection
    from selenium.webdriver.remote.webdriver import WebDriver
except ImportError as error:
    raise ImportError(
        "Selenium is not installed. Install with: pip install sincpro-framework[desktop]"
    ) from error

SCREENS_ARE_OPEN = "the screens are open"
"""What the window writes in its log once a person can work."""
DRIVEN_ON = re.compile(r'a test drives it on (\d+)"')
"""What a window with a WebDriver server writes in its log: each one that opens has its own port."""
FIRST = "main"
"""The window of the program: with it, the ones its screens opened are closed."""
PROGRAM_FOLDER, CHOSEN = "SINCPRO_DESKTOP_PROGRAM_FOLDER", "SINCPRO_DESKTOP_CHOSEN"
"""What a tested window is told: whose backend and screens it opens, and what the person chooses."""
SECONDS_TO_ANSWER = 5
"""What a script has to answer. One that is sent while the window goes from a page to another may
never be answered, and it is asked again."""


class OpenWindow:
    """The real window of a product, driven with Selenium.

        driver = desktop.open()                       Selenium's own driver, on the screens
        driver.find_element(By.ID, "sell").click()
        desktop.close()                               as a person does: what waited is installed

    Context: it is the window a customer gets, with a WebDriver server, over the same packed backend
    and the same screens. Its data is a folder of the test, empty unless the test puts something
    in it before it opens: the one of an older version, to see it brought to this one.
    """

    def __init__(self, tested: TestedProgram, data_folder: Path) -> None:
        self.tested = tested
        self.data_folder = data_folder
        self.chosen: Path | None = None
        """The folder or the file the person chooses when a screen asks for one, said before `open`.
        That window is of the system, and no driver reaches it."""
        self._program: OpenProgram | None = None
        self._driver: WebDriver | None = None

    @property
    def is_open(self) -> bool:
        """Whether there is a window to drive."""
        return self._driver is not None

    @property
    def driver(self) -> WebDriver:
        """Selenium's driver of the window that is open."""
        if self._driver is None:
            raise exceptions.DeliveryRefused("the window is not open: call open() before")
        return self._driver

    def _is_connected(self) -> bool:
        """Whether the window that opened last answers; its driver is ready then."""
        log = self.data_folder / "logs" / "window.log"
        ports = DRIVEN_ON.findall(log.read_text(encoding="utf-8")) if log.exists() else []
        if not ports:
            return False
        try:
            socket.create_connection(("127.0.0.1", int(ports[-1])), 1).close()
        except OSError:  # it does not listen yet, or that is the port of one that was closed
            return False
        options = ArgOptions()
        options.set_capability("browserName", "tauri")
        server = ClientConfig(remote_server_addr=f"http://127.0.0.1:{ports[-1]}")
        self._driver = Remote(RemoteConnection(client_config=server), options=options)
        self._driver.set_script_timeout(SECONDS_TO_ANSWER)
        return True

    def _failure(self) -> str | None:
        """What the window says when the program did not start."""
        if not self.driver.find_elements(By.CSS_SELECTOR, "main details:not([hidden])"):
            return None
        return self.driver.find_element(By.TAG_NAME, "main").text

    def _is_settled(self) -> bool:
        """Whether there is something for a person to do: the screens, or the page that says why
        they did not open."""
        try:
            address, state = self.driver.execute_script(
                "return [location.origin, document.readyState]"
            )
            on_the_screens = address.startswith("http://127.0.0.1:") and state == "complete"
            return on_the_screens or self._failure() is not None
        except WebDriverException:  # it is going from one page to the other
            return False

    def close(self) -> None:
        """Close the window of the program, whichever the driver is on, and wait until nothing of
        it runs."""
        program, driver = self._program, self._driver
        self._program = self._driver = None
        if program is None:
            return
        if driver is None:
            program.end()
            return
        try:
            driver.switch_to.window(FIRST)
            driver.close()
        except Exception:  # it ended while it was answering
            pass
        program.wait_for_its_end()

    def open(self, allows_failure: bool = False) -> WebDriver:
        """Open the program, wait for its screens and answer the driver.

        A program that does not start is refused with what the person would read and with its logs;
        with `allows_failure`, the driver is on that page, for a test that provokes it.
        """
        variables = {}
        if self.tested.program_folder is not None:
            variables[PROGRAM_FOLDER] = str(self.tested.program_folder)
        if self.chosen is not None:
            variables[CHOSEN] = str(self.chosen)
        program = OpenProgram(self.tested.window, self.data_folder, variables)
        self._program = program
        program.wait(self._is_connected, "a test could drive it")
        program.wait(self._is_settled, "its screens were open")
        failure = self._failure()
        if failure is not None and not allows_failure:
            self.close()
            raise exceptions.DeliveryRefused(f"{failure}\n{logs_of(self.data_folder)}")
        return self.driver
