"""Where messages are kept.

`MessageStore` is the port: append, query, fetch. `EventLog` is the built-in — the context's
event table, through the repository. `CachedStore` wraps any store and remembers the messages
fetched by id, in this process, up to a limit. A page is never cached: the next cursor has to
see what was just written. A project that keeps messages in Slack or Discord implements the
same three operations; this package does not speak to them.
"""

from collections import OrderedDict
from typing import Any, Protocol


class MessageStore(Protocol):
    """Append a message, query a page, fetch one by id."""

    def append(self, message: Any) -> None:
        """Keep `message`. The record it is about is already on it."""

    def query(self, event: type, criteria: Any) -> Any:
        """The page of `event` the criteria names."""

    def fetch(self, event: type, identity: str) -> Any:
        """The message `identity`, or `None` when that event has none."""


class EventLog:
    """The built-in store: the repository, and through it the context's event table."""

    def __init__(self, repository: Any) -> None:
        self._repository = repository

    def append(self, message: Any) -> None:
        self._repository.save(message)

    def query(self, event: type, criteria: Any) -> Any:
        return self._repository.search(event, criteria)

    def fetch(self, event: type, identity: str) -> Any:
        return self._repository.get(event, identity)


class CachedStore:
    """A `MessageStore` that remembers messages fetched by id.

    The cache is this process's, bounded by `limit` (the least recently fetched leaves).
    `query` always goes through, so a page and its cursor stay honest. `append` remembers
    the message it just kept.
    """

    def __init__(self, inner: MessageStore, limit: int = 256) -> None:
        self._inner = inner
        self._limit = limit if isinstance(limit, int) and limit > 0 else 256
        self._fetched: OrderedDict[tuple[str, str], Any] = OrderedDict()

    def append(self, message: Any) -> None:
        self._inner.append(message)
        self._remember(message)

    def query(self, event: type, criteria: Any) -> Any:
        return self._inner.query(event, criteria)

    def fetch(self, event: type, identity: str) -> Any:
        key = (_name(event), identity)
        found = self._fetched.get(key)
        if found is not None:
            self._fetched.move_to_end(key)
            return found
        found = self._inner.fetch(event, identity)
        if found is not None:
            self._remember(found)
        return found

    def _remember(self, message: Any) -> None:
        key = (_name(type(message)), message.id)
        self._fetched[key] = message
        self._fetched.move_to_end(key)
        while len(self._fetched) > self._limit:
            self._fetched.popitem(last=False)


def _name(event: type) -> str:
    """The wire name when the class has one, else the class name."""
    named = getattr(event, "name", "")
    return named if isinstance(named, str) and named else event.__name__
