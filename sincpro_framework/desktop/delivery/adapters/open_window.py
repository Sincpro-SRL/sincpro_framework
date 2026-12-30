"""The window of a product, opened by a test and closed as a person does."""

import os
import re
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path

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
DRIVEN_ON = re.compile(r'a test drives it on (\d+)"')
"""What a window with a WebDriver server writes in its log: each one that opens has its own port."""
FIRST = "main"
"""The window of the program: with it, the ones its screens opened are closed."""
DATA_FOLDER, PROGRAM_FOLDER, CHOSEN = (
    "SINCPRO_DESKTOP_DATA_FOLDER",
    "SINCPRO_DESKTOP_PROGRAM_FOLDER",
    "SINCPRO_DESKTOP_CHOSEN",
)
SECONDS_TO_OPEN, SECONDS_TO_CLOSE = 90.0, 30.0
SECONDS_TO_ANSWER = 5
"""What a script has to answer. One that is sent while the window goes from a page to another may
never be answered, and it is asked again."""


def logs_of(data_folder: Path) -> str:
    """The last of what the window and the backend wrote, for who reads why a test failed."""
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
    if sys.platform == "linux":
        (home / "temporary").mkdir(exist_ok=True)
        # Where the downloads are, as a desktop writes it at the first login.
        (home / ".config").mkdir(exist_ok=True)
        places = home / ".config" / "user-dirs.dirs"
        places.write_text('XDG_DOWNLOAD_DIR="$HOME/Downloads"\n', encoding="utf-8")
    return home


def started(
    program: Path, data_folder: Path, variables: Mapping[str, str]
) -> subprocess.Popen[bytes]:
    """The program running, in a group of its own; what it writes to a console nobody sees is beside
    its logs.

    Context: most machines of a CI cannot mount an AppImage. It opens there from its files, brought
    to the temporary folder, and the window is a child of the process that brought them.
    """
    logs = data_folder / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    home = str(home_beside(data_folder))
    machine = {
        "win32": {},
        "darwin": {"HOME": home, "CFFIXED_USER_HOME": home},
        "linux": {
            "HOME": home,
            "XDG_CONFIG_HOME": f"{home}/.config",
            "TMPDIR": f"{home}/temporary",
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
            start_new_session=sys.platform != "win32",
        )


def _is_running(process: subprocess.Popen[bytes]) -> bool:
    """Whether something of the program runs: what opened it, its window, its backend or its
    programs."""
    if process.poll() is None:
        return True
    if sys.platform == "win32":
        return False
    try:
        os.killpg(process.pid, 0)
    except OSError:  # nobody is left in its group
        return False
    return True


def _end_at_once(process: subprocess.Popen[bytes]) -> None:
    """End everything of a program that does not answer."""
    if sys.platform == "win32":
        process.kill()
    else:
        os.killpg(process.pid, signal.SIGKILL)


def _wait_for_its_end(process: subprocess.Popen[bytes], data_folder: Path) -> None:
    """Until nothing of the program runs; one that does not end is ended, and refused."""
    limit = time.monotonic() + SECONDS_TO_CLOSE
    while _is_running(process):
        if time.monotonic() > limit:
            _end_at_once(process)
            raise exceptions.DeliveryRefused(
                f"the program did not end in {SECONDS_TO_CLOSE:.0f} seconds\n{logs_of(data_folder)}"
            )
        time.sleep(0.05)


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
                f"the program ended with {code} before {what}\n{logs_of(data_folder)}"
            )
        if time.monotonic() > limit:
            _end_at_once(process)
            raise exceptions.DeliveryRefused(
                f"{SECONDS_TO_OPEN:.0f} seconds passed before {what}\n{logs_of(data_folder)}"
            )
        time.sleep(0.05)


def _end(process: subprocess.Popen[bytes], data_folder: Path) -> None:
    """Ask everything of the program to end, as the system does when the person closes their
    session."""
    if sys.platform == "win32":
        asked = ["taskkill", "/PID", str(process.pid)]
        subprocess.run(asked, check=False, capture_output=True)
    else:
        os.killpg(process.pid, signal.SIGTERM)
    _wait_for_its_end(process, data_folder)


def open_as_a_customer(program: Path, data_folder: Path) -> None:
    """Open an installed program with nothing that drives it, wait for its screens and end it."""

    def is_open() -> bool:
        log = data_folder / "logs" / "window.log"
        return log.exists() and SCREENS_ARE_OPEN in log.read_text(encoding="utf-8")

    process = started(program, data_folder, {})
    _wait(process, data_folder, is_open, "its screens were open")
    _end(process, data_folder)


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
        process, driver = self._process, self._driver
        self._process = self._driver = None
        if process is None:
            return
        if driver is None:
            _end(process, self.data_folder)
            return
        try:
            driver.switch_to.window(FIRST)
            driver.close()
        except Exception:  # it ended while it was answering
            pass
        _wait_for_its_end(process, self.data_folder)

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
        process = started(self.tested.window, self.data_folder, variables)
        self._process = process
        _wait(process, self.data_folder, self._is_connected, "a test could drive it")
        _wait(process, self.data_folder, self._is_settled, "its screens were open")
        failure = self._failure()
        if failure is not None and not allows_failure:
            self.close()
            raise exceptions.DeliveryRefused(f"{failure}\n{logs_of(self.data_folder)}")
        return self.driver
