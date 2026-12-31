"""A read whose changes a client may stream: its DTO says the topic the application tells them
on (`ChangeNotice`), and a REST wire opens that topic by calling it as the caller.

    class InteractionRead(InteractionQuery):
        @classmethod
        def notice_topic(cls, bounded_context, key):
            return f"interaction:{bounded_context}.{cls.interaction}:{key}"

The read answers the same topic (`topic` in its response): a stream opens a topic only when the
caller's read answers it, so it never tells what the read would not show.
"""

from typing import Protocol, runtime_checkable


@runtime_checkable
class Noticed(Protocol):
    """A read DTO whose changes are told on a topic. The read that opens a topic takes the
    topic's last part as its `id` — or, when the DTO says it (`notice_payload(key)`), the
    payload it answers; a DTO with no `id` is read as the caller's own."""

    @classmethod
    def notice_topic(cls, bounded_context: str, key: str) -> str:
        """The topic of what `key` names in `bounded_context` — the start of every topic this
        read answers with an empty `key`."""
        ...
