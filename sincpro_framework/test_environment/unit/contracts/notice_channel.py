"""`NoticeChannelContract`: the behaviour every `NoticeChannel` owes, as a test class to inherit.

    class TestRedisNoticeChannel(NoticeChannelContract):
        def make_channels(self):
            server = fakeredis.FakeServer()
            return (RedisNoticeChannel(fakeredis.FakeRedis(server=server)),
                    RedisNoticeChannel(fakeredis.FakeRedis(server=server)))

`make_channels` answers two channels as two replicas see one engine — the same object twice for
a channel of one process. pytest collects the inherited `test_*` methods. Nothing here imports
pytest.
"""

import threading

from sincpro_framework.data_layer.store import NoticeChannel

WITHIN = 5.0
"""Seconds a topic announced has to reach a listener."""


class NoticeChannelContract:
    """Inherit, answer `make_channels`, and run with pytest."""

    def make_channels(self) -> tuple[NoticeChannel, NoticeChannel]:
        """Answer two channels on one engine — the one that listens, the one that announces."""
        raise NotImplementedError("answer two channels on one engine")

    def test_a_topic_announced_on_one_is_heard_on_the_other(self) -> None:
        """A listener hears what the other side announces, the topic as it was said. It may
        start listening a moment after it subscribed, so the topic is announced again until it
        is heard."""
        listening, announcing = self.make_channels()
        heard: list[str] = []
        got = threading.Event()

        def told(topic: str) -> None:
            heard.append(topic)
            got.set()

        stop = listening.listen(told)
        try:
            for _ in range(int(WITHIN / 0.1)):
                announcing.announce("balance:billing:C-1")
                if got.wait(0.1):
                    break
        finally:
            stop()
        if "balance:billing:C-1" not in heard:
            raise AssertionError("a topic announced was not heard")

    def test_a_listener_stopped_hears_nothing_more(self) -> None:
        """Once `stop` returned, nothing more reaches the listener."""
        listening, announcing = self.make_channels()
        heard: list[str] = []
        stop = listening.listen(heard.append)
        stop()
        announcing.announce("balance:billing:C-1")
        threading.Event().wait(0.3)
        if heard:
            raise AssertionError("a stopped listener heard a topic")
