"""`ChangeNotice` and `NoticeChannel`: what changed, told without its data, and the channel that
wakes the processes waiting on it.

    ChangeNotice(topic="balance:billing:C-1", position="10")
    ChangeNotice(topic="conversation:sales.Order:0192…", position="0193…")

A notice says that something was stored, and where it stands now — never what it is: a client
that hears one reads again through the same operation it read with, with the caller's own
rights. A topic names what changed, the same for every replica; a position is whatever the
writer counts with — an interaction's version, the last event of a conversation — compared, never
ordered.

Two jobs, two places: where each topic stands is saved on a `KeyValueStore` — the context's —, and
a `NoticeChannel` wakes whoever waits — Redis pub/sub, Postgres `LISTEN`/`NOTIFY`, this process's
memory. A channel that wakes nobody in another process (memory) leaves them reading the positions
again every so often: what is announced arrives sooner, nothing more.
"""

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import ClassVar

from sincpro_framework.sincpro_abstractions import DataTransferObject


class ChangeNotice(DataTransferObject):
    """One topic, and where it stands now — empty when nothing is stored under it."""

    NAMESPACE: ClassVar[str] = "SINCPRO_NOTICE"
    """The section of the store each topic's position is saved under, and the channel a store
    announces on."""

    topic: str
    position: str = ""


class NoticeChannel(ABC):
    """How the processes waiting on topics are woken: a topic announced reaches every listener
    in every process that shares the channel — Redis pub/sub, Postgres `LISTEN`/`NOTIFY`, or
    this process's memory.

        stop = channel.listen(lambda topic: woken.set())
        channel.announce("balance:billing:C-1")     every listener hears the topic
        stop()

    A channel only wakes: where a topic stands is the store's (`ChangeNotices`), read again
    every so often, so an announcement lost — a channel down, a process restarting — is never a
    change lost.
    """

    @abstractmethod
    def announce(self, topic: str) -> None:
        """Tell every listener that `topic` was written. One that cannot be told is not an
        error: the positions are read again."""

    @abstractmethod
    def listen(self, heard: Callable[[str], None]) -> Callable[[], None]:
        """Call `heard` with each topic announced from now on — in a thread of the channel's
        own, so it only wakes somebody up — and answer what stops it."""
