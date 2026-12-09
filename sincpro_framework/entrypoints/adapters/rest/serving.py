"""The REST route table served on Starlette — the `[rest]` extra: each route's endpoint, the
OpenAPI document, its docs page, its liveness and readiness probes, a standalone app and uvicorn
to run it.

    routes(rest_routes, challenges, document, is_healthy, "sincpro-rest", readiness=checks.answer)
    ->  [Route("/billing/command-issue-invoice", methods=["POST"]), ...,
         Route("/openapi.json"), Route("/docs"), Route("/healthz"), Route("/readyz")]
    run(app(routes), "127.0.0.1", 8080)

Context: the route table and the document are built without a web library (`routing`,
`openapi`); Starlette is only what serves them, imported inside these functions.
"""

import asyncio
import json
import math
import time
from collections.abc import AsyncIterator, Callable, Sequence
from datetime import timedelta
from typing import Any

from sincpro_framework.aio.async_threads import on_async_thread
from sincpro_framework.auth import AccessControl, Credentials, Unauthenticated
from sincpro_framework.entrypoints.adapters.rest import exceptions
from sincpro_framework.entrypoints.adapters.rest.routing import (
    RestRoute,
    call_route,
    failure_answer,
    out_of_place,
    payload_from_query,
)
from sincpro_framework.entrypoints.infrastructure.http import (
    document_tag,
    merge_http_context,
)

REST_MISSING = (
    "Starlette/uvicorn is not installed. Install with: pip install sincpro-framework[rest]"
)
DOCS_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>{title}</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui.css"></head>
<body><div id="ui"></div>
<script src="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
<script>SwaggerUIBundle({{url: "{openapi}", dom_id: "#ui"}});</script></body></html>"""


async def payload_of(request: Any, route: RestRoute) -> dict[str, Any]:
    """The payload a request carries for `route`, before any validation — the DTO's.

        GET  /billing/invoices/F-9?status=open
        ->  {"status": "open", "invoice_id": "F-9"}
        POST /billing/command-issue-invoice  {"total": 10}  ->  {"total": 10}

    1. A field of the DTO sent where the method does not read it — in a `GET`'s body, in any
       other method's query string — is `InvalidRequest` (400), naming it: never dropped.
    2. `GET`: the query string, each non-plain field decoded from JSON.
    3. Any other method: the body, a JSON object — or `InvalidRequest` (400).
    Final: the path's fields over either.
    """
    from_url = request.method == "GET"
    raw = await request.body()
    misplaced = out_of_place(
        (route.operation.json_schema.get("properties") or {}).keys(),
        from_url,
        request.query_params,
        raw,
    )
    if misplaced:
        where = "the URL" if from_url else "the body"
        raise exceptions.InvalidRequest(
            f"{request.method} reads {', '.join(misplaced)} from {where}: send it there"
        )
    if from_url:
        payload = payload_from_query(dict(request.query_params), route.operation.json_schema)
    else:
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise exceptions.InvalidRequest(f"the body is not JSON: {error}") from error
        if not isinstance(payload, dict):
            raise exceptions.InvalidRequest("the body is a JSON object of the DTO's fields")
    return {**payload, **request.path_params}


KEEP_ALIVE = 15.0
"""Seconds between the comments a quiet watch sends, so a proxy does not close it."""


def _event(event_id: str, kind: str, data: Any) -> str:
    """One Server-Sent Event: its id, its kind and its data as one line of JSON."""
    lines = [f"id: {event_id}"] if event_id else []
    lines += [f"event: {kind}", f"data: {json.dumps(data, default=str)}"]
    return "\n".join(lines) + "\n\n"


async def _watching(
    request: Any,
    route: RestRoute,
    payload: dict[str, Any],
    first: Any,
    last: str | None,
    context: Any,
    credentials: Credentials,
    every: timedelta,
    lasting: timedelta,
) -> AsyncIterator[str]:
    """The events of one watch, from the answer of its `first` call: the route called again
    every `every`, each new event told as `change`, for `lasting` — then the stream ends and
    the client reconnects with `Last-Event-ID`.

    1. What each answer tells (`dto.watched`), but the event already told last.
    2. A later call that fails is told once as `error`, with its problem, and ends the watch:
       the reconnect's first call answers its status, and `EventSource` stops there.
    3. A quiet watch sends a comment every `KEEP_ALIVE` seconds.
    Final: the client left, or `lasting` passed.
    """
    dto: Any = route.operation.dto
    ends = time.monotonic() + lasting.total_seconds()
    quiet_since = time.monotonic()
    body = first
    while True:
        found, payload = dto.watched(payload, body)
        for event_id, data in found:
            if event_id == last:
                continue
            last = event_id
            quiet_since = time.monotonic()
            yield _event(event_id, "change", data)
        if time.monotonic() - quiet_since >= KEEP_ALIVE:
            quiet_since = time.monotonic()
            yield ": keep-alive\n\n"
        await asyncio.sleep(every.total_seconds())
        if time.monotonic() >= ends or await request.is_disconnected():
            return
        status, body = await on_async_thread(
            route.bus, call_route, route, payload, context, credentials
        )
        if status != 200:
            yield _event("", "error", body)
            return


def routes(
    rest_routes: Sequence[RestRoute],
    challenges: Callable[[Unauthenticated | None], list[str]],
    document: Callable[[], dict[str, Any]],
    is_healthy: Callable[[], bool],
    title: str,
    openapi_path: str | None = "/openapi.json",
    docs_path: str | None = "/docs",
    health_path: str | None = "/healthz",
    readiness: Callable[[], tuple[int, dict[str, Any]]] | None = None,
    ready_path: str | None = "/readyz",
    watch_every: timedelta = timedelta(seconds=1),
    watch_lasting: timedelta = timedelta(minutes=5),
) -> list[Any]:
    """The Starlette routes of `rest_routes`, mountable into any app — every use case, and,
    unless `None`, the OpenAPI document, its docs page, a liveness check and — given
    `readiness` — a readiness check.

        routes(rest_routes, challenges, document, is_healthy, "sincpro-rest")
        ->  [Route("/billing/command-issue-invoice", methods=["POST"]), ...,
             Route("/openapi.json"), Route("/docs"), Route("/healthz")]
        routes(..., openapi_path=None, health_path=None)  ->  the use cases only

    1. Starlette imported — refused with the extra-install hint without it.
    2. One `Route` per REST route, named by its `operationId`, whose endpoint:
       2.1 reads the payload (`payload_of`) — an unreadable one answered 400;
       2.2 merges the context the caller carried (`merge_http_context`);
       2.3 runs `call_route` on the bus's async threads, with the request's credentials;
       2.4 answers its `(status, body)` as JSON — a 401 with the `challenges`.
    2.5 A read whose DTO is watched (`entrypoints.domain.watching.Watched`) is watched at
        `GET <path>/changes` too — its fields in the query string, as `EventSource` sends
        them: the first call answered as any request when it fails, else Server-Sent Events,
        the read repeated every `watch_every`, for `watch_lasting` (`_watching`).
    3. The OpenAPI `document` at `openapi_path`, built per request.
    4. The Swagger UI page at `docs_path` — only when there is a document to read.
    5. The liveness check at `health_path` — 200 `ok`, or 503 `unhealthy`.
    Final: the readiness check at `ready_path` — `readiness()` in a worker thread, its status
    and body: every check, or the problem naming those that failed.
    """
    try:
        from starlette.requests import Request  # pyright: ignore[reportMissingImports]
        from starlette.responses import (  # pyright: ignore[reportMissingImports]
            HTMLResponse,
            JSONResponse,
            Response,
            StreamingResponse,
        )
        from starlette.routing import Route  # pyright: ignore[reportMissingImports]
    except ImportError as error:
        raise ImportError(REST_MISSING) from error

    def headers_of(status: int, body: Any) -> dict[str, str] | None:
        """The headers a failure carries: a 401 the buses' challenges in `WWW-Authenticate`,
        one that says how long to wait `Retry-After`."""
        headers: dict[str, str] = {}
        refusal = (
            Unauthenticated.from_error_body(body.get("error")) if status == 401 else None
        )
        if status == 401 and (refusals := challenges(refusal)):
            headers["www-authenticate"] = ", ".join(refusals)
        wait = body.get("error", {}).get("retry_after") if status >= 400 else None
        if wait is not None:
            headers["retry-after"] = str(math.ceil(wait))
        return headers or None

    def endpoint(route: RestRoute) -> Any:
        """The Starlette endpoint of one route."""

        async def answer(request: Request) -> JSONResponse:
            """Answer one request on this route.

            1. The payload out of the request — a 400 when it cannot be read.
            2. The context the caller carried (`merge_http_context`).
            3. `call_route` on the bus's async threads, with the request's credentials.
            Final: its `(status, body)` as JSON — a 401 with the buses' challenges in
            `WWW-Authenticate`, a failure that says how long to wait with `Retry-After`.
            """
            try:
                payload = await payload_of(request, route)
            except exceptions.InvalidRequest as error:
                status, body = failure_answer(error)
                return JSONResponse({"error": body}, status_code=status)
            context = merge_http_context(request.headers) or None
            access = AccessControl.of(route.bus)
            raw = await request.body() if access is not None and access.needs_body else None
            status, body = await on_async_thread(
                route.bus,
                call_route,
                route,
                payload,
                context,
                Credentials.from_asgi(request.scope, body=raw),
            )
            return JSONResponse(body, status_code=status, headers=headers_of(status, body))

        return answer

    def watching(route: RestRoute) -> Any:
        """The Starlette endpoint watching one read route."""

        async def watch(request: Request) -> Response:
            """A watch of this read.

            1. The payload, resumed past `Last-Event-ID` (`watch_from`) — 400 when unreadable.
            2. The first call, as any request: a failure is answered with its status and
               headers, never as a stream — `EventSource` does not reconnect to a 401 or 404.
            Final: the stream from its answer (`_watching`).
            """
            try:
                payload = await payload_of(request, route)
            except exceptions.InvalidRequest as error:
                status, body = failure_answer(error)
                return JSONResponse({"error": body}, status_code=status)
            dto: Any = route.operation.dto
            last = request.headers.get("last-event-id")
            payload = dto.watch_from(payload, last)
            context = merge_http_context(request.headers) or None
            credentials = Credentials.from_asgi(request.scope)
            status, body = await on_async_thread(
                route.bus, call_route, route, payload, context, credentials
            )
            if status != 200:
                return JSONResponse(
                    body, status_code=status, headers=headers_of(status, body)
                )
            stream = _watching(
                request,
                route,
                payload,
                body,
                last,
                context,
                credentials,
                watch_every,
                watch_lasting,
            )
            return StreamingResponse(
                stream,
                media_type="text/event-stream",
                headers={"cache-control": "no-cache", "x-accel-buffering": "no"},
            )

        return watch

    served = [
        Route(
            route.path,
            endpoint(route),
            methods=list(route.methods),
            name=route.operation_id,
        )
        for route in rest_routes
    ]
    served += [
        Route(
            f"{route.path}/changes",
            watching(route),
            methods=["GET"],
            name=f"{route.operation_id}Changes",
        )
        for route in rest_routes
        if route.watched
    ]
    if openapi_path is not None:

        async def openapi(request: Request) -> Response:
            """The OpenAPI document, built per request — it follows the catalog —, tagged with
            its content's fingerprint: a client that already holds it is answered `304`."""
            written = document()
            tag = document_tag(written)
            if request.headers.get("if-none-match") == tag:
                return Response(status_code=304, headers={"ETag": tag})
            return JSONResponse(written, headers={"ETag": tag})

        served.append(Route(openapi_path, openapi, methods=["GET"]))
    if docs_path is not None and openapi_path is not None:
        page = DOCS_PAGE.format(title=title, openapi=openapi_path)

        async def docs(_request: Request) -> HTMLResponse:
            """A Swagger UI page reading `openapi_path`."""
            return HTMLResponse(page)

        served.append(Route(docs_path, docs, methods=["GET"]))
    if health_path is not None:

        async def health(_request: Request) -> JSONResponse:
            """200 `{"status": "ok"}` while every bus is built, else 503 `unhealthy`."""
            healthy = is_healthy()
            return JSONResponse(
                {"status": "ok" if healthy else "unhealthy"},
                status_code=200 if healthy else 503,
            )

        served.append(Route(health_path, health, methods=["GET"]))
    if readiness is not None and ready_path is not None:

        async def ready(_request: Request) -> JSONResponse:
            """200 and every check while each passes, else 503 and the problem naming them."""
            status, body = await asyncio.to_thread(readiness)
            return JSONResponse(body, status_code=status)

        served.append(Route(ready_path, ready, methods=["GET"]))
    return served


def app(
    served: Sequence[Any],
    middleware: Sequence[Any] | None = None,
    lifespan: Any | None = None,
    **starlette_kwargs: Any,
) -> Any:
    """A standalone Starlette app of `served` — `middleware` (CORS, `IdentityMiddleware`, a
    rate limit), a `lifespan`, and anything else Starlette takes."""
    try:
        from starlette.applications import Starlette  # pyright: ignore
    except ImportError as error:
        raise ImportError(REST_MISSING) from error
    return Starlette(
        routes=list(served),
        middleware=list(middleware) if middleware else None,
        lifespan=lifespan,
        **starlette_kwargs,
    )


def run(asgi_app: Any, host: str = "127.0.0.1", port: int = 8080, **kwargs: Any) -> None:
    """Serve `asgi_app` with uvicorn until stopped — a quick start; a deployment serves the app
    with its own server and settings. `kwargs` go to `uvicorn.run`."""
    try:
        import uvicorn  # pyright: ignore[reportMissingImports]
    except ImportError as error:
        raise ImportError(REST_MISSING) from error
    uvicorn.run(asgi_app, host=host, port=port, **kwargs)
