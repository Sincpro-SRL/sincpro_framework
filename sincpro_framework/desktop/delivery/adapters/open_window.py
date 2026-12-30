"""The window of a product, opened by a test and closed as a person does."""

import os
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path

from sincpro_framework.desktop.adapters.local_server import free_port
from sincpro_framework.desktop.delivery.domain import exceptions
from sincpro_framework.desktop.delivery.domain.tested_program import TestedProgram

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
DATA_FOLDER, PROGRAM_FOLDER, WEBDRIVER_PORT = (
    "SINCPRO_DESKTOP_DATA_FOLDER",
    "SINCPRO_DESKTOP_PROGRAM_FOLDER",
    "TAURI_WEBDRIVER_PORT",
)
SECONDS_TO_OPEN, SECONDS_TO_CLOSE = 90.0, 30.0
SECONDS_TO_ANSWER = 5
"""What a script has to answer. One that is sent while the window goes from a page to another may
never be answered, and it is asked again."""


def _logs(data_folder: Path) -> str:
    """Everything the window and the backend wrote, for who reads why a test failed."""
    return "\n".join(
        f"--- {log.name}\n{log.read_text(encoding='utf-8', errors='replace')[-4000:]}"
        for log in sorted((data_folder / "logs").glob("*.log"))
    )


def home_beside(data_folder: Path) -> Path:
    """The home of a person who never opened the program: what the window exports and what its web
    view saves goes there, and not to the one of who runs the tests. Windows has no other."""
    if sys.platform == "win32":
        return Path.home()
    home = data_folder.with_name("home")
    (home / "Downloads").mkdir(parents=True, exist_ok=True)
    if (
        sys.platform == "linux"
    ):  # where that folder is, as a desktop writes it at the first login
        (home / ".config").mkdir(exist_ok=True)
        places = home / ".config" / "user-dirs.dirs"
        places.write_text('XDG_DOWNLOAD_DIR="$HOME/Downloads"\n', encoding="utf-8")
    return home


def _started(
    program: Path, data_folder: Path, variables: Mapping[str, str]
) -> subprocess.Popen[bytes]:
    """The program running; what it writes to a console nobody sees is beside its logs. An AppImage
    opens on a machine that cannot mount it, as most of the ones of a CI."""
    logs = data_folder / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    home = str(home_beside(data_folder))
    machine = {
        "win32": {},
        "darwin": {"HOME": home, "CFFIXED_USER_HOME": home},
        "linux": {
            "HOME": home,
            "XDG_CONFIG_HOME": f"{home}/.config",
            "APPIMAGE_EXTRACT_AND_RUN": "1",
        },
    }[sys.platform]
    with (logs / "console.log").open("ab") as console:
        return subprocess.Popen(
            [str(program)],
            env={**os.environ, **machine, DATA_FOLDER: str(data_folder), **variables},
            stdin=subprocess.DEVNULL,
            stdout=console,
            stderr=console,
        )


def _wait(
    process: subprocess.Popen[bytes],
    data_folder: Path,
    is_done: Callable[[], bool],
    what: str,
) -> None:
    """Until `is_done`; refused with the logs when the program ends before, or takes too long."""
    limit = time.monotonic() + SECONDS_TO_OPEN
    while not is_done():
        code = process.poll()
        if code == 0:
            raise exceptions.DeliveryRefused(
                "the program is already open on this machine, and it opens once: close it"
            )
        if code is not None:
            raise exceptions.DeliveryRefused(
                f"the program ended with {code} before {what}\n{_logs(data_folder)}"
            )
        if time.monotonic() > limit:
            process.kill()
            raise exceptions.DeliveryRefused(
                f"{SECONDS_TO_OPEN:.0f} seconds passed before {what}\n{_logs(data_folder)}"
            )
        time.sleep(0.05)


def _end(process: subprocess.Popen[bytes]) -> None:
    """Ask the program to end, as the system does when the person closes their session."""
    if sys.platform == "win32":
        asked = ["taskkill", "/PID", str(process.pid)]
        subprocess.run(asked, check=False, capture_output=True)
    else:
        process.terminate()
    try:
        process.wait(SECONDS_TO_CLOSE)
    except subprocess.TimeoutExpired:
        process.kill()
        raise


def open_as_a_customer(program: Path, data_folder: Path) -> None:
    """Open an installed program with nothing that drives it, wait for its screens and end it."""

    def is_open() -> bool:
        log = data_folder / "logs" / "window.log"
        return log.exists() and SCREENS_ARE_OPEN in log.read_text(encoding="utf-8")

    process = _started(program, data_folder, {})
    _wait(process, data_folder, is_open, "its screens were open")
    _end(process)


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
        self._port = 0
        self._process: subprocess.Popen[bytes] | None = None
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
        """Whether the window answers; its driver is ready then."""
        try:
            socket.create_connection(("127.0.0.1", self._port), 1).close()
        except OSError:  # nobody listens yet
            return False
        options = ArgOptions()
        options.set_capability("browserName", "tauri")
        server = ClientConfig(remote_server_addr=f"http://127.0.0.1:{self._port}")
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
        """Close the window, and wait until nothing of the program runs."""
        process, driver = self._process, self._driver
        self._process = self._driver = None
        if process is None:
            return
        if driver is None:
            _end(process)
            return
        try:
            driver.close()
        except Exception:  # it ended while it was answering
            pass
        try:
            process.wait(SECONDS_TO_CLOSE)
        except subprocess.TimeoutExpired:
            process.kill()
            raise

    def open(self, allows_failure: bool = False) -> WebDriver:
        """Open the program, wait for its screens and answer the driver.

        A program that does not start is refused with what the person would read and with its logs;
        with `allows_failure`, the driver is on that page, for a test that provokes it.
        """
        self._port = free_port()
        variables = {WEBDRIVER_PORT: str(self._port)}
        if self.tested.program_folder is not None:
            variables[PROGRAM_FOLDER] = str(self.tested.program_folder)
        process = _started(self.tested.window, self.data_folder, variables)
        self._process = process
        _wait(process, self.data_folder, self._is_connected, "a test could drive it")
        _wait(process, self.data_folder, self._is_settled, "its screens were open")
        failure = self._failure()
        if failure is not None and not allows_failure:
            self.close()
            raise exceptions.DeliveryRefused(f"{failure}\n{_logs(self.data_folder)}")
        return self.driver
