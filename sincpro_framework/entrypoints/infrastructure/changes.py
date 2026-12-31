"""A stream of changes on HTTP: the topics a client names, each authorized by the read that
answers it, then their notices as Server-Sent Events — what every REST wire serves at
`GET /changes`.

    GET /changes?topic=interaction:sales.BuyTicket:T-9&topic=conversation:sales.Order:0192…

    event: notice
    data: {"topic": "interaction:sales.BuyTicket:T-9", "position": "1765300000123"}

The application tells what changed (`use_context().notices()`); the wire only carries it. A
topic is opened by the read whose DTO says it (`notice_topic`) — the interaction's `read`, a
record's `Timeline`, the caller's `Inbox` —, called as the caller like any request: a refusal is
answered with its status before any stream, and a read that answers another topic is not the
caller's to hear. Then each notice is one event: the client reads again, through the same
operation, when the position it holds is not the one told. Each topic's position is told once
when the stream opens.
"""

import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Sequence
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from sincpro_framework.context.entrypoint.bus_store import notices_of
from sincpro_framework.data_layer.store import ChangeNotices, watch_notices
from sincpro_framework.entrypoints.domain import exceptions
from sincpro_framework.entrypoints.domain.noticed import Noticed

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext

KEEP_ALIVE = 15.0
"""Seconds between the comments a quiet stream sends, so a proxy does not close it."""
UNSEEN = "\x00"
"""The position a stream starts from: no topic stands there, so each one is told at once."""


def noticed_reads(
    reads: Iterable[tuple["BoundedContext", type]],
) -> list[tuple[str, "BoundedContext", type[Noticed]]]:
    """The reads a topic may open, each with the start of the topics it answers — the
    longest first, so the most precise wins.

        noticed_reads([(sales, BuyTicketRead), (sales, QueryOrderTimeline)])
        ->  [("conversation:sales.Order:", sales, QueryOrderTimeline),
             ("interaction:sales.BuyTicket:", sales, BuyTicketRead)]
    """
    found = [
        (dto.notice_topic(bounded_context.name, ""), bounded_context, dto)
        for bounded_context, dto in reads
        if isinstance(dto, type) and issubclass(dto, Noticed)
    ]
    return sorted(found, key=lambda one: len(one[0]), reverse=True)


def read_of(
    noticed: Sequence[tuple[str, "BoundedContext", type[Noticed]]], topic: str
) -> tuple["BoundedContext", type, dict[str, Any]]:
    """The bus, the read and its payload that open `topic`: the key after the read's start —
    the payload the DTO makes of it (`notice_payload`), else its `id`, else the caller's own
    read (an inbox). `TopicNotFound` for a topic no read answers."""
    for start, bounded_context, dto in noticed:
        if topic.startswith(start):
            key = topic[len(start) :]
            payload_of = getattr(dto, "notice_payload", None)
            if payload_of is not None:
                return bounded_context, dto, payload_of(key)
            fields = getattr(dto, "model_fields", {})
            return bounded_context, dto, ({"id": key} if "id" in fields else {})
    raise exceptions.TopicNotFound(f"no read answers the topic {topic}")


def topics_of(named: Sequence[str], at_most: int | None = None) -> list[str]:
    """The topics a request names, each once, in order — `ClientError` for none, or for more than
    the project lets one stream name.

        topics_of(["bell:ana", "order:7", "bell:ana"])          ->  ["bell:ana", "order:7"]
        topics_of(["bell:ana", "order:7"], at_most=1)           ->  ClientError
    """
    topics = list(dict.fromkeys(one for one in named if one))
    if not topics:
        raise exceptions.ClientError("name at least one topic: GET /changes?topic=…")
    if at_most is not None and len(topics) > at_most:
        raise exceptions.ClientError(
            f"one stream listens to {at_most} topics at most, not {len(topics)}"
        )
    return topics


def answered_topic(topic: str, answer: Any) -> None:
    """A read that opened `topic` answers it: one that answers another is not the caller's to
    hear — told as not found, as a record the caller cannot read is."""
    told = answer.get("topic") if isinstance(answer, dict) else getattr(answer, "topic", None)
    if told != topic:
        raise exceptions.TopicNotFound(f"the topic {topic} is not one the caller may hear")


def watched_by_store(
    opened: Sequence[tuple[str, "BoundedContext"]],
) -> list[tuple[ChangeNotices, dict[str, str]]]:
    """Each topic under the store and channel its bus tells it on (`notices_of`) — one group
    per store, every topic `UNSEEN` so its position is told when the stream opens."""
    groups: dict[int, tuple[ChangeNotices, dict[str, str]]] = {}
    for topic, bounded_context in opened:
        notices = notices_of(bounded_context)
        group = groups.setdefault(id(notices.store), (notices, {}))
        group[1][topic] = UNSEEN
    return list(groups.values())


async def event_stream(
    watched: Sequence[tuple[ChangeNotices, dict[str, str]]],
    disconnected: Callable[[], Awaitable[bool]],
    lasting: timedelta,
) -> AsyncIterator[str]:
    """The notices of `watched` as Server-Sent Events, until the client leaves or `lasting`
    passed — `EventSource` then reconnects, and each topic is opened by its read again: a
    caller who lost the right to read stops hearing.

    1. Each notice as one `notice` event — its topic and position, nothing else.
    2. A quiet stream sends a comment every `KEEP_ALIVE` seconds.
    Final: the client left — asked after every round — or `lasting` passed.
    """
    ends = time.monotonic() + lasting.total_seconds()
    quiet_since = time.monotonic()
    async for moved in watch_notices(watched):
        for notice in moved:
            quiet_since = time.monotonic()
            data = json.dumps({"topic": notice.topic, "position": notice.position})
            yield f"event: notice\ndata: {data}\n\n"
        if time.monotonic() - quiet_since >= KEEP_ALIVE:
            quiet_since = time.monotonic()
            yield ": keep-alive\n\n"
        if time.monotonic() >= ends or await disconnected():
            return


STREAM_HEADERS = {"cache-control": "no-cache", "x-accel-buffering": "no"}
"""What a stream answers with besides its type: nothing cached, nothing buffered by a proxy."""
