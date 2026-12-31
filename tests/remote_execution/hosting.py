"""Hosting a context in this process for a test — over gRPC (`serve(..., Attach.THREAD)`) or HTTP
(the open host route on an app of its own) — and the address a caller dials."""

from collections.abc import Iterator

from starlette.applications import Starlette

from sincpro_framework import BoundedContext
from sincpro_framework.remote_execution import Attach, serve_bounded_contexts
from sincpro_framework.remote_execution.entrypoint.http import (
    open_host_routes,
)
from sincpro_framework.test_environment.infrastructure.http_server import ThreadedHttpServer

TRANSPORTS = ("grpc", "http")


def host_over(transport: str, contexts: list[BoundedContext]) -> Iterator[str]:
    """Host `contexts` over `transport` in this process; the base address a caller dials."""
    if transport == "grpc":
        host = serve_bounded_contexts(contexts, "127.0.0.1:0", Attach.THREAD)
        try:
            yield f"grpc://{host.address}"
        finally:
            host.stop(0)
        return
    server = ThreadedHttpServer(Starlette(routes=open_host_routes(contexts)), "127.0.0.1", 0)
    server.start()
    try:
        yield server.address
    finally:
        server.stop()
