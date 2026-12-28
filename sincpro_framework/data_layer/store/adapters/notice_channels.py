"""The channels a change notice wakes the waiting with — in this process, or across every replica
on Redis pub/sub. Postgres' `LISTEN`/`NOTIFY` is `data_layer.orm.PostgresNoticeChannel`, beside the
database it needs.

    InMemoryNoticeChannel()                               this process: what a test and a single
                                                    replica need
    RedisNoticeChannel(redis.Redis.from_url(url))         every replica on one Redis
    store_context_in(store, notice_channel=RedisNoticeChannel(client))   named where the context is saved

Context: one channel per process listens for every topic — a hundred open streams are a hundred
callbacks, not a hundred connections (`Listeners`). Each library is imported only when its channel
is built: the `[redis]` extra is the project's.
"""

import threading
from collections.abc import Callable
from typing import Any

from sincpro_framework.data_layer.store.domain.key_value import KeyValueStore
from sincpro_framework.data_layer.store.domain.notice import ChangeNotice, NoticeChannel
from sincpro_framework.data_layer.store.infrastructure.listeners import Heard, Listeners
from sincpro_framework.sincpro_logger import logger


class InMemoryNoticeChannel(NoticeChannel):
    """This process's channel: every listener of the process hears every topic announced in
    it, in the announcer's thread. Nobody in another replica does — they read the positions
    again."""

    def __init__(self) -> None:
        self._listeners = Listeners(name="memory-notices")

    def announce(self, topic: str) -> None:
        self._listeners.tell(topic)

    def listen(self, heard: Heard) -> Callable[[], None]:
        return self._listeners.add(heard)


class RedisNoticeChannel(NoticeChannel):
    """Redis pub/sub: one `PUBLISH` on `{prefix}SINCPRO_NOTICE` per notice, one subscription per
    process however many listen. `client` is a `redis.Redis`, yours: its pool, its TLS."""

    def __init__(self, client: Any, prefix: str = "") -> None:
        self.client = client
        self.channel: str = prefix + ChangeNotice.NAMESPACE
        self._listeners = Listeners(self._hearing, "redis-notices")

    def _hearing(self, tell: Heard, stopped: threading.Event) -> None:
        """One subscription, each message's topic told, until `stopped` — asked at least every
        second."""
        pubsub = self.client.pubsub(ignore_subscribe_messages=True)
        try:
            pubsub.subscribe(self.channel)
            while not stopped.is_set():
                message = pubsub.get_message(timeout=1.0)
                if message is not None and message.get("type") == "message":
                    data = message["data"]
                    tell(data.decode() if isinstance(data, bytes) else str(data))
        finally:
            pubsub.close()

    def announce(self, topic: str) -> None:
        self.client.publish(self.channel, topic)

    def listen(self, heard: Heard) -> Callable[[], None]:
        return self._listeners.add(heard)


_process: InMemoryNoticeChannel | None = None
_process_lock = threading.Lock()


def process_channel(store: KeyValueStore | None = None) -> InMemoryNoticeChannel:
    """This process's memory channel, the one every context with no channel named shares — so a
    write and a stream in one process still hear each other at once. When the positions live on
    `store` and it is shared by replicas, said once: they read the positions again every second
    instead of being woken — name a channel (`store_context_in(..., notice_channel=)`)."""
    global _process
    with _process_lock:
        first = _process is None
        if _process is None:
            _process = InMemoryNoticeChannel()
    if first and store is not None and store.shared():
        logger.warning(
            "change notices are saved on a store the replicas share and announced in this "
            "process's memory: another replica hears them within a second, by reading again — "
            "name a channel to wake it at once (store_context_in(..., notice_channel=RedisNoticeChannel(...)))"
        )
    return _process
