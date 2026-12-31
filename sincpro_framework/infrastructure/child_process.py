"""A process a service spawns beside it — its crons, the worker of its queue — ends with that
service, however the service ends.

Context: `daemon=True` ends a child when its parent exits in order. A parent that is killed — out
of memory, `kill -9` — runs nothing on its way out: the child goes on alone, and the service that
is started again finds its work done twice. And a terminal sends Ctrl+C to every process it
started, so the child dies in the middle of a run before its service can ask it to finish.
"""

import multiprocessing
import signal
from collections.abc import Callable
from enum import StrEnum
from threading import Thread


class StartMethod(StrEnum):
    """How a child begins. There is no `fork`: the child would inherit the open connections of its
    service, and a database forbids two processes on one."""

    SPAWN = "spawn"
    """A new interpreter, that imports what it runs."""
    FORKSERVER = "forkserver"
    """A copy of a clean process that is started once. Not on Windows."""


def ends_with_its_service(finish: Callable[[], object]) -> None:
    """Said once by a child, in its main thread: `finish` runs when the service that spawned it is
    gone, and Ctrl+C is left to that service, which is who stops its children.

        ends_with_its_service(gateway.stop)
            ->  None; the service is killed an hour later  ->  gateway.stop() runs, the child ends
        ends_with_its_service(gateway.stop)      # in a process nobody spawned: a test, a shell
            ->  None, nothing changed: whoever runs it ends it

    Context: what tells that the service is gone is the pipe `multiprocessing` keeps between the
    two; the system closes it with the process, killed or not.
    """
    service = multiprocessing.parent_process()
    if service is None:
        return
    signal.signal(signal.SIGINT, signal.SIG_IGN)

    def finish_after_the_service() -> None:
        """Wait for as long as the service lives, then `finish`."""
        service.join()
        finish()

    Thread(target=finish_after_the_service, name="ends-with-its-service", daemon=True).start()
