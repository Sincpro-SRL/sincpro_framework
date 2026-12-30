"""What a test that starts another process asks of it."""

import os
import signal
import time

PATIENCE_SECONDS = 60
"""How long a test waits for another process before it says it failed: a spawned one imports
everything again, and a loaded machine takes its time."""


def is_running(process_id: int) -> bool:
    """Whether the system still has a process with that id."""
    try:
        os.kill(process_id, 0)
    except ProcessLookupError:
        return False
    return True


def ended_by_itself(process_id: int) -> bool:
    """Whether the process is gone before `PATIENCE_SECONDS`; one that is not is killed, so a
    test that fails leaves nothing running."""
    deadline = time.monotonic() + PATIENCE_SECONDS
    while is_running(process_id) and time.monotonic() < deadline:
        time.sleep(0.02)
    if not is_running(process_id):
        return True
    os.kill(process_id, signal.SIGKILL)
    return False
