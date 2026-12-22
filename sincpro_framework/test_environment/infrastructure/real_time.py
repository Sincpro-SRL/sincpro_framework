"""The time it really is, while a test has moved the clock of the application.

real_time()                                   ->  1798070400.0
InMemoryKeyValue(now=real_datetime)           what is kept for an hour is kept for a real one
"""

import sys
import time
from datetime import UTC, datetime


def real_time() -> float:
    """The seconds since 1970, whatever the application is told."""
    time_machine = sys.modules.get("time_machine")
    if time_machine is not None and time_machine.escape_hatch.is_travelling():
        return time_machine.escape_hatch.time.time()
    return time.time()


def real_datetime() -> datetime:
    return datetime.fromtimestamp(real_time(), UTC)
