"""How many times each outcome happened, for a test to assert on."""

import threading
from collections import Counter


class CountingObserver:
    """Told every outcome of a cache or of an idempotent run."""

    def __init__(self) -> None:
        self.counts: Counter[tuple[str, str]] = Counter()
        self._lock = threading.Lock()

    def observed(self, outcome: str, namespace: str) -> None:
        with self._lock:
            self.counts[(namespace, outcome)] += 1

    def of(self, outcome: str, namespace: str = "") -> int:
        """How many times `outcome` happened in `namespace`."""
        return self.counts[(namespace, outcome)]
