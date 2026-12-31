"""What a cache held in this process lets go of: the keys used longest ago, past a number of them.

Context: with no bound every distinct key ever asked for stays in memory, a leak that shows as a
process killed days after a deployment. It tracks keys only, never values, in the order they were
used, under one lock.
"""

import threading
from collections import OrderedDict

from sincpro_framework.data_layer.caching.domain import exceptions

MAX_ENTRIES = 10_000
"""How many values one cache holds in this process, unless it says."""


class LeastRecentlyUsed:
    """The keys a cache holds in this process, the least recently used first to go."""

    def __init__(self, max_entries: int = MAX_ENTRIES) -> None:
        """`max_entries` is the most keys held: one at least, else `ProgrammingError`."""
        if max_entries < 1:
            raise exceptions.ProgrammingError(
                f"a cache holds one value at least: max_entries={max_entries}"
            )
        self.max_entries = max_entries
        self._order: OrderedDict[str, None] = OrderedDict()
        self._lock = threading.Lock()

    def touched(self, key: str) -> None:
        """`key` was served: the most recent now. One that is not tracked stays so."""
        with self._lock:
            if key in self._order:
                self._order.move_to_end(key)

    def admitted(self, key: str) -> list[str]:
        """`key` was cached: the keys to let go of now, oldest first, never `key` itself.

        held = LeastRecentlyUsed(max_entries=2)
        held.admitted("a"); held.admitted("b"); held.touched("a")
        held.admitted("c")                                         ->  ["b"]
        """
        with self._lock:
            self._order[key] = None
            self._order.move_to_end(key)
            let_go: list[str] = []
            while len(self._order) > self.max_entries:
                oldest, _ = self._order.popitem(last=False)
                let_go.append(oldest)
            return let_go

    def forgotten(self, key: str) -> None:
        """`key` was let go of by somebody else: never answered by `admitted` afterwards."""
        with self._lock:
            self._order.pop(key, None)
