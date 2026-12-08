"""Where a conversation is kept.

The one this framework ships is the context's event table (`EventLog`). A project that also
speaks to Slack, Discord or its own inbox implements the same three operations and returns
that from `Chatter.channel`. Nothing here opens a socket to those services: the adapter is
the project's, and the record's messages stay an event log either way.
"""

from typing import Any, Protocol


class Channel(Protocol):
    """Save a message, read a page, read one. A repository does each; an adapter may do the
    same and then tell another system."""

    def save(self, message: Any) -> None:
        """Keep `message`. The record it is about is already on it."""

    def search(self, event: type, criteria: Any) -> Any:
        """The page of `event` the criteria names."""

    def get(self, event: type, identity: str) -> Any:
        """The message `identity`, or `None` when that event has none."""


class EventLog:
    """The built-in channel: the repository, and through it the context's event table."""

    def __init__(self, repository: Any) -> None:
        self._repository = repository

    def save(self, message: Any) -> None:
        self._repository.save(message)

    def search(self, event: type, criteria: Any) -> Any:
        return self._repository.search(event, criteria)

    def get(self, event: type, identity: str) -> Any:
        return self._repository.get(event, identity)
