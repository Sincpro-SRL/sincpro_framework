"""A program while it is open: started as a person does, watched, and ended with all it started."""

import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path

from sincpro_framework.entrypoints.desktop.core.infrastructure.installation_variables import (
    DATA_FOLDER,
)
from sincpro_framework.entrypoints.desktop.delivery.domain import exceptions

SECONDS_TO_OPEN, SECONDS_TO_CLOSE = 90.0, 30.0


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


class OpenProgram:
    """A program and everything it started — its window, its backend, its programs — in a group of
    their own, over the data of one folder.

        program = OpenProgram(installed, data_folder)
        program.wait(is_there, "its screens were open")
        program.end()

    What it writes to a console nobody sees is beside its logs.

    Context: most machines of a CI cannot mount an AppImage. It opens there from its files, brought
    to the temporary folder, and the window is a child of the process that brought them.
    """

    def __init__(
        self, program: Path, data_folder: Path, variables: Mapping[str, str] | None = None
    ) -> None:
        self.data_folder = data_folder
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
        given = {DATA_FOLDER: str(data_folder), **(variables or {})}
        with (logs / "console.log").open("ab") as console:
            self.process: subprocess.Popen[bytes] = subprocess.Popen(
                [str(program)],
                env={**os.environ, **machine, **given},
                stdin=subprocess.DEVNULL,
                stdout=console,
                stderr=console,
                start_new_session=sys.platform != "win32",
            )

    @property
    def is_running(self) -> bool:
        """Whether something of it runs: what opened it, its window, its backend or its programs."""
        if self.process.poll() is None:
            return True
        if sys.platform == "win32":
            return False
        try:
            os.killpg(self.process.pid, 0)
        except OSError:  # nobody is left in its group
            return False
        return True

    def _end_at_once(self) -> None:
        """End everything of a program that does not answer."""
        if sys.platform == "win32":
            self.process.kill()
        else:
            os.killpg(self.process.pid, signal.SIGKILL)

    def wait(self, is_done: Callable[[], bool], what: str) -> None:
        """Until `is_done`; refused with the logs when it ends before, or takes too long."""
        limit = time.monotonic() + SECONDS_TO_OPEN
        while not is_done():
            code = self.process.poll()
            if code == 0:
                raise exceptions.DeliveryRefused(
                    "the program is already open on this machine, and it opens once: close it"
                )
            if code is not None:
                raise exceptions.DeliveryRefused(
                    f"the program ended with {code} before {what}\n{logs_of(self.data_folder)}"
                )
            if time.monotonic() > limit:
                self._end_at_once()
                raise exceptions.DeliveryRefused(
                    f"{SECONDS_TO_OPEN:.0f} seconds passed before {what}\n"
                    f"{logs_of(self.data_folder)}"
                )
            time.sleep(0.05)

    def wait_for_its_end(self) -> None:
        """Until nothing of it runs; one that does not end is ended, and refused."""
        limit = time.monotonic() + SECONDS_TO_CLOSE
        while self.is_running:
            if time.monotonic() > limit:
                self._end_at_once()
                raise exceptions.DeliveryRefused(
                    f"the program did not end in {SECONDS_TO_CLOSE:.0f} seconds\n"
                    f"{logs_of(self.data_folder)}"
                )
            time.sleep(0.05)

    def end(self) -> None:
        """Ask everything of it to end, as the system does when the person closes their session."""
        if sys.platform == "win32":
            asked = ["taskkill", "/PID", str(self.process.pid)]
            subprocess.run(asked, check=False, capture_output=True)
        else:
            os.killpg(self.process.pid, signal.SIGTERM)
        self.wait_for_its_end()
