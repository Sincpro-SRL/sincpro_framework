"""`GET {path}`: the stream of changes of the topics a client names — each topic opened by the read
that answers it, run as the caller like every generated route, then their notices as Server-Sent
Events (`entrypoints.infrastructure.changes`). The document says which topics there are.

    GET /changes?topic=interaction:billing.DuesAssistant:dues-2026-12
    ->  200 text/event-stream    event: notice  data: {"topic": …, "position": "1765…"}
    GET /changes?topic=interaction:billing.DuesAssistant:<another owner's id>
    ->  404, the problem the read answered — never a stream
"""

from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Any

from fastapi import Request
from fastapi.responses import StreamingResponse
from fastapi.routing import APIRoute

from sincpro_framework.aio.async_threads import on_async_thread
from sincpro_framework.bounded_context import BoundedContext
from sincpro_framework.data_layer.store import ChangeNotice
from sincpro_framework.entrypoints.adapters.rest.calling import (
    acting_credentials,
    request_context,
    run_on_bus,
)
from sincpro_framework.entrypoints.adapters.rest.problems import BUSES_STATE, problem_response
from sincpro_framework.entrypoints.infrastructure import changes


def _described(
    noticed: Sequence[tuple[str, BoundedContext, type]],
    operation_ids: Mapping[type, str],
    topics_max: int | None,
) -> dict[str, Any]:
    """What the document says of the stream: the topics a client names, `topics_max` at most when
    the project says so, and in `x-sincpro-topics` what each read's topics start with, beside the
    read that opens them.

        {"parameters": [{"name": "topic", "in": "query", …}],
         "x-sincpro-topics": [{"topic": "conversation:shop.Order:{key}", "read": "QueryTimeline"}]}
    """
    topics: dict[str, Any] = {"type": "array", "items": {"type": "string"}}
    if topics_max is not None:
        topics["maxItems"] = topics_max
    return {
        "parameters": [
            {
                "name": "topic",
                "in": "query",
                "required": True,
                "style": "form",
                "explode": True,
                "schema": topics,
            }
        ],
        "x-sincpro-topics": [
            {"topic": f"{start}{{key}}", "read": operation_ids[dto]}
            for start, _, dto in noticed
        ],
    }


def changes_route(
    path: str,
    noticed: Sequence[tuple[str, BoundedContext, type]],
    operation_ids: Mapping[type, str],
    lasting: timedelta,
    topics_max: int | None = None,
) -> APIRoute:
    """The route of the stream of changes over the reads `noticed` (`changes.noticed_reads`),
    each stream for `lasting` and of `topics_max` topics at most, when the project says so.
    `operation_ids` names each read in the document (`_described`).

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
        opened: list[tuple[str, BoundedContext]] = []
        for topic in topics:
            bounded_context, dto, payload = changes.read_of(noticed, topic)
            setattr(request.state, BUSES_STATE, [bounded_context])
            answer = await on_async_thread(
                bounded_context,
                run_on_bus,
                bounded_context,
                dto.model_validate(payload),
                credentials,
                context,
            )
            changes.answered_topic(topic, answer)
            opened.append((topic, bounded_context))
        return StreamingResponse(
            changes.event_stream(
                changes.watched_by_store(opened), request.is_disconnected, lasting
            ),
            media_type="text/event-stream",
            headers=changes.STREAM_HEADERS,
        )

    return APIRoute(
        path,
        served,
        methods=["GET"],
        name="changes",
        operation_id="changes",
        summary="Stream the changes of the topics the reads answer",
        description="Each `notice` says a topic and where it stands: what is on screen is read again.",
        response_class=StreamingResponse,
        responses={
            200: {
                "description": "Server-Sent Events: `notice`, a topic and where it stands",
                "content": {
                    "text/event-stream": {"itemSchema": ChangeNotice.model_json_schema()}
                },
            },
            404: problem_response("A topic no read answers, or one the caller's does not"),
        },
        openapi_extra=_described(noticed, operation_ids, topics_max),
    )
