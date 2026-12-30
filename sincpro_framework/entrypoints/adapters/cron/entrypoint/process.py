"""`CronProcess`: the crons in a process of their own — the default way to run them beside a
service.

    def build_crons() -> CronGateway:           # a module-level function: it runs in the child
        return CronGateway([cron_payments])

    crons = CronProcess(build_crons).start()    # at service startup
    ...
    crons.stop()                                # at shutdown: finishes the runs in progress

Context: a service's requests and its crons do not share a thread, a pool or a crash. The child
is spawned, never forked, so what `build` creates — engines, pools, buses — is its own; a bus
cannot cross a process anyway, which is why the child builds the gateway itself. The same shape
as `BackgroundQueue`. A deployment that is only crons runs `CronGateway(...).run()` directly.

The crons end with their service, however it ends: stopped, interrupted with Ctrl+C — which only
the service obeys — or killed. Either way the runs in progress finish first.
"""

import multiprocessing
from collections.abc import Callable
from contextlib import suppress
from multiprocessing.connection import Connection
from multiprocessing.context import ForkServerProcess, SpawnProcess
from threading import Thread
from typing import Literal

from sincpro_framework import exceptions
from sincpro_framework.entrypoints.adapters.cron.entrypoint.gateway import CronGateway
from sincpro_framework.infrastructure.child_process import ends_with_its_service

STOP = b"stop"
"""The word `stop()` sends to the child."""


def _serve(build: Callable[[], CronGateway], told: Connection) -> None:
    """The child: build the gateway and run it until its service says stop, or is gone.

    1. The gateway, built here. It stops when the service is gone (`ends_with_its_service`).
    2. A thread waits for the word of `stop()`. The pipe closed without it is no word: nobody
       kept the `CronProcess`, and the crons go on for as long as their service does.
    3. The gateway looks in this thread until it is stopped.
    Final: returns once the runs in progress finished.
    """
    gateway = build()
    ends_with_its_service(gateway.stop)

    def stop_when_told() -> None:
        """Wait for the word, then stop the gateway — which ends `run`."""
        with suppress(EOFError):
            told.recv_bytes()
            gateway.stop()

    Thread(target=stop_when_told, daemon=True).start()
    gateway.run()
    gateway.wait()


class CronProcess:
    """Context: never forked — a forked child inherits the parent's database connections — so
    `context` is `spawn` or `forkserver`."""

    def __init__(
        self,
        build: Callable[[], CronGateway],
        context: Literal["spawn", "forkserver"] = "spawn",
    ) -> None:
        """`build` is a module-level function — the child imports it by name — that builds the
        `CronGateway`; nothing starts until `start`."""
        self.build = build
        self._context = (
            multiprocessing.get_context("forkserver")
            if context == "forkserver"
            else multiprocessing.get_context("spawn")
        )
        self._word: Connection | None = None
        self.process: SpawnProcess | ForkServerProcess | None = None

    def is_alive(self) -> bool:
        """Whether the child was started and has not exited — what a liveness probe asks."""
        return self.process is not None and self.process.is_alive()

    def start(self) -> "CronProcess":
        """Spawn the child — a daemon named `crons` that builds the gateway and runs it — and
        hand this back, so `crons = CronProcess(build_crons).start()` reads in one line.

            CronProcess(build_crons).start()   ->  the same CronProcess, is_alive() True
            crons.stop(); crons.start()        ->  a new child
            crons.start()                      # already running
                ->  raises ProgrammingError("these crons are already running: …")

        Context: the word to stop travels by a pipe of this child's own, and never by an
        `Event`: setting one waits for whoever was waiting on it, and a child that died never
        answers.
        """
        if self.is_alive():
            raise exceptions.ProgrammingError(
                "these crons are already running: call stop() before starting them again, or "
                "every tick would run twice"
            )
        told, self._word = self._context.Pipe(duplex=False)
        process = self._context.Process(
            target=_serve, args=(self.build, told), name="crons", daemon=True
        )
        process.start()
        told.close()
        self.process = process
        return self

    def stop(self, timeout: float = 30.0) -> None:
        """Ask the child to stop looking and finish its runs; terminate it after `timeout`.

            crons.stop()            ->  None; runs in progress finished, the child exited
            crons.stop(timeout=5)   ->  None; a child still running after 5 s is terminated
            crons.stop()            # the child had died   ->  None, at once
            CronProcess(build_crons).stop()   ->  None, nothing was started

        Either way `process` is `None` after it, so `is_alive` answers `False`.
        """
        if self.process is None or self._word is None:
            return
        with suppress(OSError):  # the child had died: nobody reads the word
            self._word.send_bytes(STOP)
        self._word.close()
        self.process.join(timeout)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(1)
        self.process = None
