"""`ApplicationClock`: what day and hour the application believes it is, for the length of a test run.

Context: a due date, a session that ends, the close of a month are rules about time, and a test that waits
for the day to come passes today and fails on the 31st. Only what tells the date moves — `datetime.now`,
`date.today`, `time.time` —, in every process, and it goes on running from there; what measures how long
something takes (`time.monotonic`) does not, so no timeout of the application, nor of the test, is met by it.
The clock of a database server is another machine's: SQL that asks for its `now()` is told the real one.
"""

import threading
from datetime import UTC, datetime
from typing import Any

from sincpro_framework.test_environment.domain import exceptions
from sincpro_framework.test_environment.infrastructure.real_time import real_time
from sincpro_framework.test_environment.infrastructure.test_run_storage import TestRunStorage


def _time_machine() -> Any:
    try:
        import time_machine  # pyright: ignore[reportMissingImports]
    except ImportError as error:
        raise exceptions.InvalidConfiguration(
            "moving the clock needs time-machine: pip install sincpro-framework[testing]"
        ) from error
    return time_machine


class ApplicationClock:
    """The clock of this process, as far from the real one as the open test run says."""

    def __init__(self, storage: TestRunStorage) -> None:
        self.storage = storage
        self._lock = threading.Lock()
        self._offset = 0.0
        self._travelling: Any = None

    def _move(self, offset: float) -> None:
        """This process `offset` seconds away from the real time."""
        with self._lock:
            if offset == self._offset:
                return
            if self._travelling is not None:
                self._travelling.stop()
                self._travelling = None
            if offset:
                self._travelling = _time_machine().travel(real_time() + offset)
                self._travelling.start()
            self._offset = offset

    def travel_to(self, moment: datetime) -> datetime:
        """It is `moment`, here at once and in any other process from its
        next request or use case on."""
        if moment.tzinfo is None:
            raise exceptions.InvalidConfiguration(
                f"{moment.isoformat()} says no time zone: which moment it is depends on it"
            )
        offset = moment.timestamp() - real_time()
        self.storage.keep_clock(offset)
        self._move(offset)
        return datetime.now(UTC)

    def follow(self) -> None:
        """This process at the time the open test run says; at the real one when it says none."""
        self._move(self.storage.clock())

    def go_back(self) -> None:
        """The real time again, everywhere."""
        self.storage.forget_clock()
        self._move(0.0)
