"""`Hold`: one run at a time on a service's test environment.

    hold.take("run-7f3a", "nightly regression", timedelta(minutes=10))
    hold.check("run-7f3a")     passes, and the hold lasts ten minutes more
    hold.check("run-91bc")     EnvironmentHeld: held by nightly regression for 9 min 58 s more

Context: a run empties the databases it starts from, so two runs on one QA environment ruin each
other and both fail for no reason of the code. The hold expires on its own: a run that was
cancelled leaves the environment free. An environment nobody holds answers everybody.
"""

import threading
import time
from collections.abc import Callable
from datetime import timedelta

from sincpro_framework.testing.domain import exceptions


class Hold:
    """Who holds a test environment, and until when."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._run = ""
        self._holder = ""
        self._lasts = 0.0
        self._until = 0.0

    def _is_held_by(self, run: str) -> bool:
        """Whether `run` holds the environment, and not nobody; refused, naming the holder, while
        another run does. Asked with the lock taken."""
        left = self._until - self._clock()
        if not self._run or left <= 0:
            return False
        if run != self._run:
            raise exceptions.EnvironmentHeld(
                f"the test environment is held by {self._holder} for "
                f"{timedelta(seconds=round(left))} more"
            )
        return True

    def check(self, run: str) -> None:
        """Let `run` through, renewing its hold; refused, naming the holder, while another run
        holds the environment."""
        with self._lock:
            if self._is_held_by(run):
                self._until = self._clock() + self._lasts

    def take(self, run: str, holder: str, lasts: timedelta) -> None:
        """Hold the environment for `run`, under the name a person reads; refused while another
        run holds it."""
        if not run:
            raise exceptions.ProgrammingError("a hold names the run it is for")
        with self._lock:
            self._is_held_by(run)
            self._run, self._holder = run, holder
            self._lasts = lasts.total_seconds()
            self._until = self._clock() + self._lasts

    def release(self, run: str) -> None:
        """Leave the environment free; nothing when `run` does not hold it."""
        with self._lock:
            if run == self._run:
                self._run = ""
