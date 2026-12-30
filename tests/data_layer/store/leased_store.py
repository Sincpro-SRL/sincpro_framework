"""A store whose time a test moves, so a lease outlives its own on any machine, however slow."""

import threading
from datetime import UTC, datetime, timedelta
from typing import Any

from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue


class LeasedStore(InMemoryKeyValue):
    """`store.passes(20)`: twenty seconds go by, and what is leased in it was renewed since."""

    def __init__(self) -> None:
        self.at = datetime(2026, 10, 23, tzinfo=UTC)
        self._renewed = threading.Event()
        super().__init__(now=lambda: self.at)

    def replace(self, *args: Any, **options: Any) -> bool:
        written = super().replace(*args, **options)
        self._renewed.set()
        return written

    def passes(self, seconds: float) -> None:
        self.at += timedelta(seconds=seconds)
        for _ in range(2):  # the first renewal may have begun before those seconds passed
            self._renewed.clear()
            assert self._renewed.wait(30), "nothing renews the lease"
