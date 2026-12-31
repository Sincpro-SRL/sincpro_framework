"""The HTTP host of bounded contexts: one route to mount on the ASGI app a service already has.

    app.router.routes.extend(open_host_routes([catalog, execution]))      # FastAPI
    Starlette(routes=[*my_routes, *open_host_routes([catalog])])          # Starlette

Context: `POST /sincpro/contexts/execute` answers what `http://` addresses in a context map send
(`remote_execution.adapters.http`) — on the same address, port, ingress and TLS as
the service's REST API, so hosting a bounded context needs no second server. The execution runs
on the bus's async threads, as the bus is synchronous — the same execution the gRPC host runs
(`services.hosted_execution.execute_hosted`). The body and the answer are each one message
(`sincpro_framework.remote_execution.domain.payload`).
"""

import base64
from collections.abc import Sequence
from typing import TYPE_CHECKING

from sincpro_framework.aio.async_threads import on_async_thread
from sincpro_framework.observability import process
from sincpro_framework.observability.tracing.propagation import TRACE_HEADERS
from sincpro_framework.plugins.auth import Credentials
from sincpro_framework.remote_execution.adapters.http import (
    BOUNDED_CONTEXT_HEADER,
    ERROR_DETAILS_HEADER,
    ERROR_KIND_HEADER,
    ERROR_MODULE_HEADER,
    PATH,
)
from sincpro_framework.remote_execution.domain import exceptions
from sincpro_framework.remote_execution.domain.failure_codec import FailureCodec
from sincpro_framework.remote_execution.services.hosted_execution import execute_hosted
from sincpro_framework.sincpro_logger import logger

RPC_MISSING = "Starlette is not installed. Install with: pip install sincpro-framework[rpc]"

try:
    from starlette.requests import Request
    from starlette.responses import Response
    from starlette.routing import Route
except ImportError as error:  # pragma: no cover - depends on the installed extra
    raise ImportError(RPC_MISSING) from error

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext


def open_host_routes(bounded_contexts: "Sequence[BoundedContext]") -> list[Route]:
    """The route that hosts `bounded_contexts` for calling services, keyed by their names — they
    run in this process, whatever the context map says.

        Starlette(routes=[*open_host_routes([billing]), *gateway.routes()])
        POST <PATH>  x-sp-bounded-context: billing   {"type": "billing.CommandPay", ...}
        ->  200 {"type": "billing.ResponsePay", "data": {...}}
        POST <PATH>  x-sp-bounded-context: sales     ->  404 "this service does not host ..."

    1. The bounded context from its header; the message — the DTO's identity, its values, the
       request context — from the body.
    2. Executed on the bus's async threads (`execute_hosted`).
    3. Final: 200 with the answer's message; 404 when this service does not host the bounded
       context; 500 naming the raised class and its details in headers, its message as the body.
    """
    by_name = {one.name: one for one in bounded_contexts}
    for bounded_context in bounded_contexts:
        bounded_context.run_here()

    async def execute(request: Request) -> Response:
        """One call from a calling service — the steps above; `execute_hosted` runs off the
        event loop, so the route never blocks it."""
        name = request.headers.get(BOUNDED_CONTEXT_HEADER, "")
        carrier = {
            key: request.headers[key] for key in TRACE_HEADERS if key in request.headers
        }
        body = await request.body()
        try:
            answer = await on_async_thread(
                by_name.get(name),
                execute_hosted,
                by_name,
                name,
                body,
                carrier,
                Credentials.from_asgi(request.scope, "service"),
            )
        except exceptions.BoundedContextNotHosted as error:
            return Response(str(error), status_code=404, media_type="text/plain")
        except Exception as error:
            if not process.was_reported(error):
                logger.exception("execution for a calling service failed on %s", name)
            return Response(
                str(error),
                status_code=500,
                media_type="text/plain",
                headers={
                    ERROR_MODULE_HEADER: type(error).__module__,
                    ERROR_KIND_HEADER: type(error).__qualname__,
                    ERROR_DETAILS_HEADER: base64.b64encode(
                        FailureCodec.details(error)
                    ).decode(),
                },
            )
        return Response(answer, media_type="application/json")

    return [Route(PATH, execute, methods=["POST"])]
