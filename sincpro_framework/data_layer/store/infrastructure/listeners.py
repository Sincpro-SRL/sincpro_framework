"""`Listeners`: who a store tells each announced topic, and the one thread that hears the engine.

    listeners = Listeners(hearing, "redis-notices")
    stop = listeners.add(lambda topic: woken.set())       the thread starts with the first
    listeners.tell("balance:billing:C-1")     every listener called
    stop()                                                the thread ends with the last

One thread per store and process, whatever the number of clients waiting: a hundred open streams
are a hundred callbacks, not a hundred connections to the engine. The thread runs `hearing` until
the last listener leaves; an engine that fails is heard again a second later, and meanwhile the
positions are read as if it never announced.
"""

import threading
from collections.abc import Callable

from sincpro_framework.sincpro_logger import logger

Heard = Callable[[str], None]
"""What a store calls with each message it hears of its channel."""
Hearing = Callable[[Heard, threading.Event], None]


class Listeners:
    """The callbacks of one store, and — given `hearing` — the thread that feeds them."""

    def __init__(self, hearing: Hearing | None = None, name: str = "notices") -> None:
        """`hearing(tell, stopped)` hears the engine and calls `tell` with each topic, until
        `stopped` is set; none for a store whose announcements are its own calls."""
        self.hearing = hearing
        self.name = name
        self._heard: set[Heard] = set()
        self._lock = threading.Lock()
        self._stopped: threading.Event | None = None

    def tell(self, topic: str) -> None:
        """Every listener called with `topic`; one that raises is logged, the others still
        are."""
        with self._lock:
            listening = list(self._heard)
        for heard in listening:
            try:
                heard(topic)
            except Exception as error:
                logger.warning(f"{self.name}: a listener of {topic} failed: {error}")

    def _hear(self, hearing: Hearing, stopped: threading.Event) -> None:
        """`hearing` until `stopped`, heard again a second after it fails."""
        while not stopped.is_set():
            try:
                hearing(self.tell, stopped)
            except Exception as error:
                logger.warning(f"{self.name}: not heard, tried again in a second: {error}")
                stopped.wait(1.0)

    def add(self, heard: Heard) -> Callable[[], None]:
        """`heard` called with each topic from now on; the thread started with the first
        listener. Answers what removes it — and ends the thread with the last."""
        with self._lock:
            self._heard.add(heard)
            if self.hearing is not None and self._stopped is None:
                self._stopped = threading.Event()
                threading.Thread(
                    target=self._hear,
                    args=(self.hearing, self._stopped),
                    name=self.name,
                    daemon=True,
                ).start()

        def stop() -> None:
            with self._lock:
                self._heard.discard(heard)
                if not self._heard and self._stopped is not None:
                    self._stopped.set()
                    self._stopped = None

        return stop
