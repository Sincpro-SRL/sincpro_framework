"""The tools of a build — npm, PyInstaller, Tauri — each with what it says in a file of its own."""

import os
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

from sincpro_framework.entrypoints.desktop.delivery.domain import exceptions

LAST_LINES = 30


def tool(name: str) -> str:
    """Where a tool is: `npx` is a script on Windows, which a process starts only by its path."""
    found = shutil.which(name)
    if found is None:
        raise exceptions.ToolFailed(
            f"{name} is not installed, or this console does not find it"
        )
    return found


def run_tool(
    command: Sequence[str] | str,
    folder: Path,
    log: Path,
    environment: Mapping[str, str] | None = None,
) -> None:
    """Run `command` in `folder`, with everything it says in `log`.

    A text is a line of the console, as the scripts of a frontend are. One that ends with an error
    is refused with the last lines it wrote.
    """
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("wb") as said:
        ended = subprocess.run(
            command,
            cwd=folder,
            env={**os.environ, **(environment or {})},
            shell=isinstance(command, str),
            stdin=subprocess.DEVNULL,
            stdout=said,
            stderr=subprocess.STDOUT,
        )
    if ended.returncode:
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
        shown = command if isinstance(command, str) else " ".join(command)
        raise exceptions.ToolFailed(
            f"{shown}\nended with {ended.returncode}. Everything it said is in {log}:\n"
            + "\n".join(lines[-LAST_LINES:])
        )
