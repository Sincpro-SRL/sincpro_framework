"""`ChangeNotices`: where each topic stands, saved on a `KeyValueStore`, and the changes a client
waits for.

    notices = use_context().notices()                     where the context is saved
    notices.notify("balance:billing:C-1", "10")
    notices.positions(["balance:billing:C-1"])
        ->  [ChangeNotice(topic="balance:billing:C-1", position="10")]

    async for moved in watch_notices([(notices, {"balance:billing:C-1": "10"})]):
        ...                                               the topics whose position moved

**Why the store.** A client is connected to one replica and the write lands on another: the
position of each topic is a key every replica reads (`SINCPRO_NOTICE:<topic>`), so a notice is
never lost to a replica that was not listening — it is read again every `every`. The channel
(`NoticeChannel`: Redis, Postgres, this process's memory) wakes the waiting sooner.

**What it is not.** A notice carries no data and no history: a client that hears one reads again,
through the operation it read with. Two writes between two reads are one notice — the client
reads the last.
"""

import asyncio
from collections.abc import AsyncGenerator, Callable, Sequence
from datetime import timedelta

from sincpro_framework.data_layer.store.domain.key_value import KeyValueStore
from sincpro_framework.data_layer.store.domain.notice import ChangeNotice, NoticeChannel
from sincpro_framework.sincpro_logger import logger


class ChangeNotices:
    """Where each topic stands, saved on `store` for `ttl` from its last write, and `channel`,
    what wakes whoever waits."""

    def __init__(
        self,
        store: KeyValueStore,
        channel: NoticeChannel,
        ttl: timedelta = timedelta(days=1),
        every: timedelta = timedelta(seconds=1),
    ) -> None:
        """`every` is how often a waiting client reads the positions again when nothing woke
        it — what a replica another channel does not reach relies on."""
        self.store = store
        self.channel = channel
        self.ttl = ttl
        self.every = every

    def notify(self, topic: str, position: str) -> ChangeNotice:
        """`topic` stands at `position` now: saved for every replica, then announced. A channel
        that cannot announce is not an error: whoever waits reads the position again."""
        self.store.set(f"{ChangeNotice.NAMESPACE}:{topic}", position.encode(), self.ttl)
        try:
            self.channel.announce(topic)
        except Exception as error:
            logger.warning(f"{topic}: its change was saved and not announced: {error}")
        return ChangeNotice(topic=topic, position=position)

    def positions(self, topics: Sequence[str]) -> list[ChangeNotice]:
        """Where each topic stands, in that order — empty for one never told."""
        found = self.store.get_many([f"{ChangeNotice.NAMESPACE}:{topic}" for topic in topics])
        return [
            ChangeNotice(topic=topic, position="" if value is None else value.decode())
            for topic, value in zip(topics, found, strict=True)
        ]

    def listen(self, heard: Callable[[str], None]) -> Callable[[], None]:
        """`heard` called with each topic the channel announces."""
        return self.channel.listen(heard)


async def watch_notices(
    watched: Sequence[tuple[ChangeNotices, dict[str, str]]],
) -> AsyncGenerator[list[ChangeNotice]]:
    """The topics whose position moved from the one the client holds, as they move — on any
    number of stores, each with the positions the client last saw.

    1. A listener on each store wakes the wait when one of its topics is announced — set
       before the first read, so nothing told in between is missed.
    2. Each round reads every position — the first at once, the next when woken or `every`
       after the last: what a store that does not announce, or an announcement lost, relies on.
    3. What moved is yielded, and remembered as seen. A round where nothing moved yields an
       empty list: the caller keeps the line alive and asks whether its client is still there.
    Final: the listeners stop when the caller stops iterating.
    """
    loop = asyncio.get_running_loop()
    woken = asyncio.Event()

    def heard_by(topics: set[str]) -> Callable[[str], None]:
        def heard(topic: str) -> None:
            if topic in topics:
                loop.call_soon_threadsafe(woken.set)

        return heard

    stops = [notices.listen(heard_by(set(known))) for notices, known in watched]
    every = min((notices.every for notices, _ in watched), default=timedelta(seconds=1))
    try:
        while True:
            woken.clear()
            moved: list[ChangeNotice] = []
            for notices, known in watched:
                found = await asyncio.to_thread(notices.positions, list(known))
                for notice in found:
                    if notice.position != known[notice.topic]:
                        known[notice.topic] = notice.position
                        moved.append(notice)
            yield moved
            try:
                await asyncio.wait_for(woken.wait(), every.total_seconds())
            except TimeoutError:
                pass
    finally:
        for stop in stops:
            stop()
