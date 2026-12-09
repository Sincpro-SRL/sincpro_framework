"""`ChangeNotice` and `Announces`: what changed, told without its data, and a store that wakes the
processes waiting on it.

    ChangeNotice(topic="balance:billing:C-1", position="10")
    ChangeNotice(topic="conversation:sales.Order:0192…", position="0193…")

A notice says that something was stored, and where it stands now — never what it is: a client
that hears one reads again through the same operation it read with, with the caller's own
rights. A topic names what changed, the same for every replica; a position is whatever the
writer counts with — an interaction's version, the last event of a conversation — compared, never
ordered.

A store that `Announces` tells every process listening that a topic was written: Redis pub/sub,
Postgres `LISTEN`/`NOTIFY`, the process itself in memory. Without it, the positions are read
again every so often: what is announced arrives sooner, nothing more.
"""

from collections.abc import Callable
from typing import ClassVar, Protocol, runtime_checkable

from sincpro_framework.sincpro_abstractions import DataTransferObject


class ChangeNotice(DataTransferObject):
    """One topic, and where it stands now — empty when nothing is stored under it."""

    NAMESPACE: ClassVar[str] = "SINCPRO_NOTICE"
    """The section of the store each topic's position is saved under, and the channel a store
    announces on."""

    topic: str
    position: str = ""


@runtime_checkable
class Announces(Protocol):
    """A store that tells the processes listening that a topic was written.

    stop = store.listen(lambda topic: woken.set())
    store.announce("balance:billing:C-1")     every listener hears the topic
    stop()
    """

    def announce(self, topic: str) -> None:
        """Tell every listener, in every process that shares the store, that `topic` was
        written. One that cannot be told is not an error: the positions are read again."""
        ...

    def listen(self, heard: Callable[[str], None]) -> Callable[[], None]:
        """Call `heard` with each topic announced from now on — in a thread of the store's own,
        so it only wakes somebody up — and answer what stops it."""
        ...
