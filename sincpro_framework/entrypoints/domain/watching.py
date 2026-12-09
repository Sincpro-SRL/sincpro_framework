"""A read a screen watches: the same call repeated, and only what is new told — over
Server-Sent Events on the REST wire (`GET <route>/changes`).

    class InteractionRead(InteractionQuery):                 the interaction's state: each version
        @classmethod
        def watched(cls, payload, answer): return [(str(answer["version"]), answer)], payload

A read DTO that defines `watched` is watched; `watch_from` resumes from the id of the last event
a client received (`Last-Event-ID`). Each repetition is a call of the use case like any other —
the caller's context, credentials and refusals —, so a watch never shows what a read would not.
Across replicas it reads what the store holds: no broker, no sticky session.
"""

from typing import Any, Protocol


class Watched(Protocol):
    """A read DTO a screen may watch."""

    @classmethod
    def watch_from(cls, payload: dict[str, Any], last_event_id: str | None) -> dict[str, Any]:
        """The payload of the first call, resumed past `last_event_id` when the client sent
        one."""
        ...

    @classmethod
    def watched(
        cls, payload: dict[str, Any], answer: dict[str, Any]
    ) -> tuple[list[tuple[str, Any]], dict[str, Any]]:
        """What `answer` tells — `(event id, data)` each, in order — and the payload of the
        next call. An event whose id is the last one told is not told again."""
        ...
