"""`GET {path}`: the stream of changes of the topics a client names, on the FastAPI wire — each
topic opened by the read that answers it, run as the caller like every generated route, then
their notices as Server-Sent Events (`entrypoints.infrastructure.changes`).

    GET /changes?topic=interaction:billing.DuesAssistant:dues-2026-12
    ->  200 text/event-stream    event: notice  data: {"topic": …, "position": "1765…"}
    GET /changes?topic=interaction:billing.DuesAssistant:<another owner's id>
    ->  404, the problem the read answered — never a stream
"""

from collections.abc import Sequence
from datetime import timedelta
from typing import Any

from starlette.requests import Request
from starlette.responses import StreamingResponse
from starlette.routing import Route

from sincpro_framework.aio.async_threads import on_async_thread
from sincpro_framework.entrypoints.adapters.fastapi.calling import (
    acting_credentials,
    request_context,
    run_on_bus,
)
from sincpro_framework.entrypoints.adapters.fastapi.problems import BUSES_STATE
from sincpro_framework.entrypoints.infrastructure import changes
from sincpro_framework.use_bus import UseFramework


def changes_route(
    path: str,
    noticed: Sequence[tuple[str, UseFramework, type]],
    lasting: timedelta,
    topics_max: int | None = None,
) -> Route:
    """The route of the stream of changes over the reads `noticed` (`changes.noticed_reads`),
    each stream for `lasting` and of `topics_max` topics at most, when the project says so.

    1. The topics in the query string — refused before any read for none or too many.
    2. Each opened by its read, run on its bus as the caller (`run_on_bus`): a refusal raises,
       and the app's problem handlers answer its status — `EventSource` does not reconnect to
       a 401 or 404 —; a read that answers another topic is a 404.
    Final: their notices as Server-Sent Events (`changes.event_stream`).
    """

    async def served(request: Request) -> Any:
        topics = changes.topics_of(request.query_params.getlist("topic"), topics_max)
        credentials = await acting_credentials(request)
        context = await request_context(request)
        opened: list[tuple[str, UseFramework]] = []
        for topic in topics:
            bus, dto, payload = changes.read_of(noticed, topic)
            setattr(request.state, BUSES_STATE, [bus])
            answer = await on_async_thread(
                bus, run_on_bus, bus, dto.model_validate(payload), credentials, context
            )
            changes.answered_topic(topic, answer)
            opened.append((topic, bus))
        return StreamingResponse(
            changes.event_stream(
                changes.watched_by_store(opened), request.is_disconnected, lasting
            ),
            media_type="text/event-stream",
            headers=changes.STREAM_HEADERS,
        )

    return Route(path, served, methods=["GET"], name="changes")
