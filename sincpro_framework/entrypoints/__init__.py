"""Entrypoints: everything that starts the application layer from outside — a wire (REST,
JSON-RPC, gRPC, MCP, FastAPI, a FastStream broker, a Lambda fed by SQS), the clock (`cron`) or
workers that run long-lived loops — and the exposure a project declares on its use cases.

Importing this package loads no extra: each gateway imports its library only once it builds or
serves (`FastApiGateway`, which is FastAPI itself, is loaded when it is asked for). So is the map of an
architecture, which reads every component of the framework: a service that never draws it starts
without it.

    from sincpro_framework.entrypoints import FastApiGateway, RpcGateway, rest, rpc

    @billing.feature(CommandIssueInvoice)
    @rest.post("/invoices", status=201)
    @rpc()
    class IssueInvoice(Feature): ...

    app = FastApiGateway([billing]).app()    # an ASGI app, returned, never started
"""

import importlib
from typing import TYPE_CHECKING, Any

from sincpro_framework.entrypoints.domain.bindings import (
    Binding,
    Deprecation,
    GrpcBinding,
    HttpMethod,
    McpBinding,
    QueueBinding,
    QueueKind,
    RestBinding,
    RpcBinding,
)
from sincpro_framework.entrypoints.domain.exceptions import NotReady
from sincpro_framework.entrypoints.domain.packed import PackedFeatureOrAppService
from sincpro_framework.entrypoints.domain.patterns import effective_patterns
from sincpro_framework.entrypoints.domain.readiness import CheckReport, ReadinessReport
from sincpro_framework.entrypoints.domain.surface import (
    Exposure,
    Group,
    ManifestEntry,
    Operation,
    Profile,
    Resolved,
    Wire,
)
from sincpro_framework.entrypoints.entrypoint.aws_lambda import sqs_handler
from sincpro_framework.entrypoints.entrypoint.client_contract import (
    client_contracts,
    export_client_contract,
)
from sincpro_framework.entrypoints.entrypoint.decorators import (
    declare,
    grpc,
    internal,
    mcp,
    queue,
    rest,
    rpc,
)
from sincpro_framework.entrypoints.entrypoint.gateway import Gateway
from sincpro_framework.entrypoints.entrypoint.grpc import GrpcGateway, bus_call
from sincpro_framework.entrypoints.entrypoint.mcp import Entrypoint, McpGateway
from sincpro_framework.entrypoints.entrypoint.queue import QueueGateway, subscribe
from sincpro_framework.entrypoints.entrypoint.rest import RestGateway
from sincpro_framework.entrypoints.entrypoint.rpc import RpcGateway
from sincpro_framework.entrypoints.entrypoint.workers import Loop, Poll, Process

if TYPE_CHECKING:
    from sincpro_framework.entrypoints.entrypoint.architecture import (
        architecture_of,
        architecture_review,
        architecture_views,
        export_architecture,
        export_architecture_view,
        focused,
    )
    from sincpro_framework.entrypoints.entrypoint.architecture_view import (
        architecture_markdown,
        architecture_view,
    )
    from sincpro_framework.entrypoints.entrypoint.fastapi import FastApiGateway

__all__ = [
    "Binding",
    "CheckReport",
    "Deprecation",
    "Entrypoint",
    "Exposure",
    "FastApiGateway",
    "Gateway",
    "Group",
    "GrpcBinding",
    "GrpcGateway",
    "HttpMethod",
    "Loop",
    "ManifestEntry",
    "McpBinding",
    "McpGateway",
    "NotReady",
    "Operation",
    "PackedFeatureOrAppService",
    "Poll",
    "Process",
    "Profile",
    "QueueBinding",
    "QueueGateway",
    "QueueKind",
    "ReadinessReport",
    "Resolved",
    "RestBinding",
    "RestGateway",
    "RpcBinding",
    "RpcGateway",
    "Wire",
    "architecture_markdown",
    "architecture_of",
    "architecture_review",
    "architecture_view",
    "architecture_views",
    "bus_call",
    "client_contracts",
    "declare",
    "effective_patterns",
    "export_architecture",
    "export_architecture_view",
    "focused",
    "export_client_contract",
    "grpc",
    "internal",
    "mcp",
    "queue",
    "rest",
    "rpc",
    "sqs_handler",
    "subscribe",
]


_LAZY = {
    "FastApiGateway": "fastapi",
    "architecture_markdown": "architecture_view",
    "architecture_of": "architecture",
    "architecture_review": "architecture",
    "architecture_view": "architecture_view",
    "architecture_views": "architecture",
    "export_architecture": "architecture",
    "export_architecture_view": "architecture",
    "focused": "architecture",
}
"""Where each name that is loaded when it is asked for is defined, under `entrypoint/`."""


def __getattr__(name: str) -> Any:
    """A name of `_LAZY`, imported now — `ImportError` naming what is not installed."""
    if name in _LAZY:
        return getattr(importlib.import_module(f"{__name__}.entrypoint.{_LAZY[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
