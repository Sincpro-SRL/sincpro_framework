"""The programs in other languages, started and ended by the backend."""

import subprocess
import sys
import time
from pathlib import Path
from threading import Event

from sincpro_framework.entrypoints.desktop.core.domain.contract import ProgramLaunch
from sincpro_framework.entrypoints.desktop.core.domain.installation import InstalledProgram
from sincpro_framework.sincpro_logger import logger

HIDDEN = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
"""Windows opens a black window for a console program unless it is told not to."""
TIME_TO_END = 5.0
"""Seconds an always-on program has to end once it was asked."""
SHORTEST_PAUSE, LONGEST_PAUSE = 1.0, 60.0


class AlwaysOnProgram:
    """A program that runs while the product is open, as a `Loop`: started again when it ends.

        AlwaysOnProgram(printer_agent, data_folder)
            input    {"contract": 1, "key": "…", "port": 51234, "data_folder": "…"}
            output   goes where the errors of this process go

    Context: closing its input is what asks it to end, so it ends too when this process is killed.
    The product goes on without one that fails: what calls it gets the error of a service that is
    down.
    """

    def __init__(self, program: InstalledProgram, data_folder: Path) -> None:
        self.program = program
        self.launch: ProgramLaunch = ProgramLaunch(
            key=program.key, port=program.port, data_folder=data_folder
        )
        self._stopping = Event()

    def _run_once(self) -> None:
        """From its start until it ends, or until it is asked to and takes too long."""
        with subprocess.Popen(
            [self.program.path], stdin=subprocess.PIPE, stdout=2, creationflags=HIDDEN
        ) as running:
            assert running.stdin is not None
            running.stdin.write(f"{self.launch.model_dump_json()}\n".encode())
            running.stdin.flush()
            while running.poll() is None and not self._stopping.wait(0.2):
                pass
            running.stdin.close()
            try:
                running.wait(TIME_TO_END)
            except subprocess.TimeoutExpired:
                logger.warning(
                    f"{self.program.name} did not end when it was asked: it is killed"
                )
                running.kill()

    def run(self) -> None:
        """Start it, and again each time it ends, waiting longer when it does not last."""
        pause = SHORTEST_PAUSE
        while not self._stopping.is_set():
            began = time.monotonic()
            try:
                self._run_once()
                said = "ended by itself"
            except OSError as error:
                said = f"did not start: {error}"
            if self._stopping.is_set():
                return
            lasted = time.monotonic() - began > LONGEST_PAUSE
            pause = SHORTEST_PAUSE if lasted else min(pause * 2, LONGEST_PAUSE)
            logger.warning(
                f"{self.program.name} {said}; it is started again in {pause:.0f} s"
            )
            self._stopping.wait(pause)

    def stop(self) -> None:
        """Ask it to end."""
        self._stopping.set()


def run_program(path: Path, arguments: list[str]) -> str:
    """Run it until it ends: what it wrote. A `CalledProcessError` has what it said when it
    failed."""
    ended = subprocess.run(
        [path, *arguments],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        creationflags=HIDDEN,
    )
    return ended.stdout
