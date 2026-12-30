"""The program in a console: while it is developed, and on a machine with no window."""

import argparse
import signal
import webbrowser
from pathlib import Path
from threading import Event

from sincpro_framework.entrypoints.desktop.core.domain.contract import (
    BackendState,
    Failed,
    Preparing,
)
from sincpro_framework.entrypoints.desktop.core.domain.folders import DesktopFolders
from sincpro_framework.entrypoints.desktop.core.domain.installation import Installation
from sincpro_framework.entrypoints.desktop.core.entrypoint.starting import (
    end_in_time,
    open_backend,
)
from sincpro_framework.entrypoints.desktop.core.infrastructure.installation_variables import (
    written_data_folder,
)


def add_run_options(parser: argparse.ArgumentParser) -> None:
    """What `run` takes, for the packed program and for the project's command line."""
    parser.add_argument(
        "--data-folder",
        type=Path,
        default=written_data_folder(),
        help="where the data is, instead of its own folder on this machine",
    )
    parser.add_argument("--port", type=int, help="the port; the one of last time by default")
    parser.add_argument(
        "--use-copy",
        action="store_true",
        help="open the data as it was before a later version changed it",
    )
    parser.add_argument(
        "--restore",
        type=Path,
        metavar="BACKUP",
        help="open this backup instead of the data, which stays in the folder of the copies",
    )
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser")


def _said(state: BackendState, installation: Installation) -> str:
    """A state, for a person who reads a console."""
    if isinstance(state, Preparing):
        step = f": {state.step} ({state.number} of {state.of})" if state.step else ""
        return f"Preparing{step}"
    if isinstance(state, Failed):
        details = {
            "The data is back as it was, from": state.restored,
            "The version that opens it is": state.needs,
            "With --use-copy it opens the data of": state.copy_of,
            "With --restore it opens the last backup:": state.backup and state.backup.file,
            "The log has more, under the number": state.trace_id,
        }
        logs = DesktopFolders(data=installation.data_folder).logs
        return "\n".join(
            [
                f"It did not start ({state.code}): {state.message}",
                *(f"  {said} {value}" for said, value in details.items() if value),
                f"  {logs}",
            ]
        )
    return f"{installation.facts.name} {state.version} is open"


def run(installation: Installation, open_browser: bool = True) -> int:
    """Open the product, say where, and close it with Ctrl+C or SIGTERM.

    1. The start the window would do, with its states as sentences.
    2. The address with the key of this start, in the browser unless told not to.
    Final: 0 when it was asked to end, 1 when it did not start. Asked twice, it ends at once.
    """
    asked = Event()

    def ask(number: int, _frame: object) -> None:
        asked.set()
        signal.signal(number, signal.SIG_DFL)

    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, ask)
    backend = open_backend(
        installation, lambda state: print(_said(state, installation), flush=True), True
    )
    if backend is None:
        end_in_time(1)
        return 1
    print(backend.first_address, flush=True)
    if open_browser:
        webbrowser.open(backend.first_address)
    while not asked.wait(0.5):  # without a limit, Windows would not hear Ctrl+C
        pass
    end_in_time(0)
    backend.close()
    return 0
