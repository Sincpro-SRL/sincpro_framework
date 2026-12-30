"""Whether a process is alive, and whether it is ready for a request: the two routes every HTTP
gateway serves to who watches it — Kubernetes, a load balancer, a mesh —, which speaks plain HTTP.

    GET /healthz   ->  200 {"status": "ok"}                     503 with a bus not built
    GET /readyz    ->  200 {"ready": true, "checks": [...]}      503 the problem naming what fails
"""

import asyncio
from collections.abc import Callable
from typing import Any

STARLETTE_MISSING = (
    "Starlette is not installed. Install with: pip install sincpro-framework[rest], "
    "sincpro-framework[rpc] or sincpro-framework[fastapi]"
)


def health_route(is_healthy: Callable[[], bool], path: str = "/healthz") -> Any:
    """The `GET` route that says whether the process is alive, asked of `is_healthy` each time: 200,
    or 503 for whoever has to start it again.

        health_route(gateway.is_healthy)   ->  Route("/healthz", methods=["GET"])
    """
    try:
        from starlette.requests import Request
        from starlette.responses import JSONResponse
        from starlette.routing import Route
    except ImportError as error:
        raise ImportError(STARLETTE_MISSING) from error

    async def health(_request: Request) -> JSONResponse:
        """200 `{"status": "ok"}` while every bus is built, else 503 `unhealthy`."""
        healthy = is_healthy()
        return JSONResponse(
            {"status": "ok" if healthy else "unhealthy"}, status_code=200 if healthy else 503
        )

    return Route(path, health, methods=["GET"])


def ready_route(
    readiness: Callable[[], tuple[int, dict[str, Any]]], path: str = "/readyz"
) -> Any:
    """The `GET` route that says whether a request may be sent to the process: what `readiness`
    answers, 200 with every check, or 503 with the problem that names those that failed.

        ready_route(gateway.readiness.answer)   ->  Route("/readyz", methods=["GET"])

    Context: a check may wait — for a database, for a broker — so it runs in a worker thread, and
    the requests in progress go on.
    """
    try:
        from starlette.requests import Request
        from starlette.responses import JSONResponse
        from starlette.routing import Route
    except ImportError as error:
        raise ImportError(STARLETTE_MISSING) from error

    async def ready(_request: Request) -> JSONResponse:
        """What `readiness` answers, a problem (RFC 9457) when a check fails."""
        status, body = await asyncio.to_thread(readiness)
        return JSONResponse(
            body,
            status_code=status,
            media_type="application/json" if status == 200 else "application/problem+json",
        )

    return Route(path, ready, methods=["GET"])
