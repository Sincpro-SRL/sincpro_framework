"""The contract with the runtime, over the standard streams of this process."""

import os
from contextlib import suppress
from threading import Lock

from sincpro_framework.entrypoints.desktop.core.domain.contract import BackendState, Launch


class RuntimeLines:
    """One line in, one JSON per line out, and the input that closes when it is time to end.

        lines = RuntimeLines()        # from here on `print` writes where the errors go
        launch = lines.launch()
        lines.say(Preparing())
        lines.wait_until_closed()

    Context: the input is read from its descriptor. A thread waiting on `sys.stdin` holds its lock,
    and Python could not end while it does.
    """

    def __init__(self) -> None:
        """Take the output for the contract: what a library prints would be read as a line of it."""
        self._output = open(os.dup(1), "w", encoding="utf-8", newline="\n")
        os.dup2(2, 1)
        self._saying = Lock()

    def launch(self) -> Launch:
        """The first line, which the runtime writes at once."""
        line = b""
        while not line.endswith(b"\n"):
            read = os.read(0, 1)
            if not read:
                break
            line += read
        return Launch.model_validate_json(line)

    def say(self, state: BackendState) -> None:
        """One line. When nobody listens any more the input is closed too, and that is what ends
        this process."""
        with self._saying, suppress(OSError):
            self._output.write(f"{state.model_dump_json(exclude_none=True)}\n")
            self._output.flush()

    def wait_until_closed(self) -> None:
        """Return when the runtime closes the input: it asks this process to end, or it is gone."""
        while os.read(0, 4096):
            pass
