"""The JSON-RPC wire on declared exposure: how a method is named, what
the build refuses, what is served — and `dispatch`, the one call path every mode runs.

    billing.issue_invoice          # {namespace}.{operation}
    billing.v2.issue_invoice       # a breaking version in the namespace

Context: the namespace is the context's group (`group(billing, namespace=...)`, the alias by
default); the operation is the DTO's name without `Command`/`Query`, in snake_case. No layer
is in any name: promoting a Feature to an ApplicationService changes no public method. A
project's own route calls `dispatch(gateway.surface(), payload, ...)` and gets exactly what the
gateway's route answers — limits, notifications, errors — because the gateway's route calls it
too.
"""

import json
import re
from collections.abc import Mapping, Sequence
from functools import cached_property
from typing import Any

from sincpro_framework.bounded_context import BoundedContext
from sincpro_framework.common.naming import snake
from sincpro_framework.entrypoints.adapters.rpc.errors import UNAUTHENTICATED
from sincpro_framework.entrypoints.adapters.rpc.jrpc import (
    DEFAULT_MAX_BATCH_SIZE,
    DEFAULT_MAX_BODY_BYTES,
    MethodIndex,
    body_too_large,
    handle_payload,
    method_object,
    openrpc_document,
    parse_error,
)
from sincpro_framework.entrypoints.domain.bindings import RpcBinding
from sincpro_framework.entrypoints.domain.surface import Group, Operation, Resolved, Wire
from sincpro_framework.entrypoints.infrastructure.components import Components
from sincpro_framework.entrypoints.infrastructure.http import merge_http_context
from sincpro_framework.plugins.auth import Credentials, Unauthenticated, security

NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
"""`namespace.operation` — dotted snake_case segments, at least two."""
LAYER_PREFIX = re.compile(r"^(Command|Query)(?=[A-Z0-9])")
STATUS_BY_REASON = {"BODY_TOO_LARGE": 413, "UNSUPPORTED_MEDIA_TYPE": 415}


def operation_name(dto_name: str) -> str:
    """`CommandIssueInvoice` → `issue_invoice`; a name that is only `Command` stays itself."""
    return snake(LAYER_PREFIX.sub("", dto_name))


def positive_limit(name: str, value: int) -> int:
    """`value`, refused with `ValueError` below 1 — a limit of 0 would refuse every
    request."""
    if value < 1:
        raise ValueError(f"RPC [{name}] must be at least 1, got {value}")
    return value


def method_name_of(resolved: Resolved[RpcBinding]) -> str:
    """The method name a resolved binding carries — every one has a name once the wire
    derived it; a binding without one is refused with `ValueError`."""
    name = resolved.binding.name
    if name is None:
        raise ValueError(f"{resolved.operation.command.__name__} has no JSON-RPC name")
    return name


class RpcSurface:
    """What the JSON-RPC wire serves: the methods by name, the limits, the OpenRPC document
    (built once, on first use) — what `dispatch` runs against."""

    def __init__(
        self,
        surface: Sequence[Resolved[RpcBinding]],
        title: str = "sincpro-rpc",
        version: str = "1.0.0",
        max_batch_size: int = DEFAULT_MAX_BATCH_SIZE,
        max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
    ) -> None:
        """Index `surface` by method name; the limits are refused below 1.

            RpcSurface([<CommandIssueInvoice in billing>]).methods
            ->  {"billing.issue_invoice": <resolved>}   — 50 a batch, 1 MiB a body
            RpcSurface(surface, max_batch_size=0)
            ->  ValueError: RPC [max_batch_size] must be at least 1, got 0

        The document is not built here — on first use of `document`.
        """
        self.methods: MethodIndex = {method_name_of(one): one for one in surface}
        self.title = title
        self.version = version
        self.max_batch_size: int = positive_limit("max_batch_size", max_batch_size)
        self.max_body_bytes: int = positive_limit("max_body_bytes", max_body_bytes)

    @cached_property
    def document(self) -> dict[str, Any]:
        """The OpenRPC document — `rpc.discover` and every method, the models their DTOs hold
        once in `components.schemas`, the limits under `x-sincpro-limits`."""
        components = Components("ErrorData")
        published = [
            method_object(name, one, components) for name, one in self.methods.items()
        ]
        return openrpc_document(
            self.title,
            published,
            version=self.version,
            schemas=components.schemas,
            max_batch_size=self.max_batch_size,
            max_body_bytes=self.max_body_bytes,
        )

    def discover(self) -> dict[str, Any]:
        """What `rpc.discover` answers — the document."""
        return self.document

    def bounded_contexts(self) -> list[BoundedContext]:
        """The buses the methods run on, each once, in the order first published."""
        return list(
            dict.fromkeys(one.operation.bounded_context for one in self.methods.values())
        )


class JsonRpcWire(Wire[RpcBinding]):
    """The JSON-RPC wire — derivation, the wire's refusals, and the served surface.

    Context: a project changes how names are derived by subclassing it (`operation_of`,
    `namespace_of`) and handing it to `RpcGateway(port=...)`; the document's title and version
    and the limits are the wire's, since what it builds carries them."""

    binding = RpcBinding

    def __init__(
        self,
        title: str = "sincpro-rpc",
        version: str = "1.0.0",
        max_batch_size: int = DEFAULT_MAX_BATCH_SIZE,
        max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
    ) -> None:
        """What the built surface carries — the document's title and version, the batch and
        body limits (refused below 1)."""
        self.title = title
        self.version = version
        self.max_batch_size: int = positive_limit("max_batch_size", max_batch_size)
        self.max_body_bytes: int = positive_limit("max_body_bytes", max_body_bytes)

    def namespace_of(self, group: Group) -> str:
        """The group's namespace — the alias made snake_case by default — and its version."""
        namespace = group.namespace or snake(group.alias)
        return f"{namespace}.{group.version}" if group.version else namespace

    def operation_of(self, dto_name: str) -> str:
        """The operation half of a method's name — `operation_name`; override to change it.

            operation_of("CommandIssueInvoice")  ->  "issue_invoice"

        The namespace half is `namespace_of`.
        """
        return operation_name(dto_name)

    def derive(self, operation: Operation, group: Group) -> RpcBinding:
        """The binding a use case gets when nothing declares its name —
        `{namespace}.{operation}`.

            derive(<CommandIssueInvoice>, Group(alias="billing", version="v2"))
            ->  RpcBinding(name="billing.v2.issue_invoice")

        A declared `name` replaces it whole.
        """
        name = f"{self.namespace_of(group)}.{self.operation_of(operation.command.__name__)}"
        return RpcBinding(name=name)

    def name_of(self, resolved: Resolved[RpcBinding]) -> str:
        """The method name — what the manifest lists the operation under."""
        return method_name_of(resolved)

    def reached_by(self, resolved: Resolved[RpcBinding]) -> dict[str, Any]:
        """The JSON-RPC method a client calls: `{"method": "billing.issue_invoice"}`."""
        return {"method": self.name_of(resolved)}

    def validate(self, surface: Sequence[Resolved[RpcBinding]]) -> list[str]:
        """Every reason the surface cannot be served on JSON-RPC — empty when it can.

            validate([<@rpc(name="Billing.Issue") on CommandIssue>])
            ->  ["CommandIssue (rpc): 'Billing.Issue' is not a namespace.operation name ..."]
            validate([<billing:CommandIssue>, <ventas:CommandIssue>, both "shared.issue"])
            ->  ["rpc: shared.issue is answered by billing:CommandIssue, ventas:CommandIssue
                 — name one with @rpc(name=...) or override(..., name=...)"]

        1. Every name is `namespace.operation`, dotted snake_case (the `rpc.` prefix is
           refused by the core, for every binding).
        2. Final: no two operations answer one name."""
        problems: list[str] = []
        by_name: dict[str, list[str]] = {}
        for one in surface:
            command = one.operation.command.__name__
            name = one.binding.name
            if name is None or not NAME_PATTERN.match(name):
                problems.append(
                    f"{command} (rpc): {name!r} is not a namespace.operation name — dotted "
                    "snake_case segments, e.g. billing.issue_invoice"
                )
                continue
            by_name.setdefault(name, []).append(f"{one.operation.alias}:{command}")
        for name, commands in by_name.items():
            if len(commands) > 1:
                problems.append(
                    f"rpc: {name} is answered by {', '.join(commands)} — name one with "
                    "@rpc(name=...) or override(..., name=...)"
                )
        return problems

    def build(self, surface: Sequence[Resolved[RpcBinding]]) -> RpcSurface:
        """The validated surface as an `RpcSurface`, with this wire's title, version and
        limits."""
        return RpcSurface(
            surface,
            title=self.title,
            version=self.version,
            max_batch_size=self.max_batch_size,
            max_body_bytes=self.max_body_bytes,
        )


type Reply = dict[str, Any] | list[Any] | None


def dispatch(
    surface: RpcSurface | Sequence[Resolved[RpcBinding]],
    payload: Any,
    credentials: Credentials | None = None,
    headers: Mapping[str, str] | None = None,
    context: Mapping[str, Any] | None = None,
) -> Reply:
    """Answer one JSON-RPC body — the path the gateway's own route runs, for a route of the
    project's under any framework.

        dispatch(gateway.build(), b'{"jsonrpc": "2.0", "id": 1,
                 "method": "billing.issue_invoice", "params": {"total": 10}}')
        ->  {"jsonrpc": "2.0", "id": 1, "result": {"invoice_id": "F-1", "total": 10}}
        dispatch(gateway.build(), b"not json")
        ->  {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, ...}}

    1. A surface as `gateway.surface()` answers is built with the default limits;
       `gateway.build()` carries the gateway's.
    2. `bytes` is the raw body: over `max_body_bytes` it is refused (`BODY_TOO_LARGE`), not
       JSON it is a parse error; anything else is the parsed JSON.
    3. `headers` give the context (`X-Correlation-Id`, `traceparent`), `context` goes over it,
       the body's `context` over both; `credentials` are authenticated by each bus's
       `AccessControl`, in this thread — the one the bus runs in.
    4. Final: the reply, or `None` when nothing is answered — `http_status` says its status.
    """
    served = surface if isinstance(surface, RpcSurface) else RpcSurface(surface)
    if isinstance(payload, bytes | bytearray):
        if len(payload) > served.max_body_bytes:
            return body_too_large(served.max_body_bytes)
        try:
            payload = json.loads(bytes(payload).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return parse_error("the body is not JSON")
    inherited = {**merge_http_context(headers or {}), **(context or {})}
    return handle_payload(
        served.methods,
        served.discover,
        payload,
        inherited or None,
        credentials,
        served.max_batch_size,
    )


def http_status(
    surface: RpcSurface | Sequence[Resolved[RpcBinding]], reply: Reply
) -> tuple[int, dict[str, str]]:
    """The HTTP status and headers a reply is sent with: 204 for nothing, 413 /
    415 for a limit, 401 + `WWW-Authenticate` for a lone unauthenticated request, else 200 —
    a JSON-RPC error is still a 200.

        http_status(surface, None)                                   ->  (204, {})
        http_status(surface, body_too_large(1048576))                ->  (413, {})
        http_status(surface, <error -32001, one request>)
        ->  (401, {"www-authenticate": <the buses' challenges, comma-joined>})
        http_status(surface, <error -32004, not found>)              ->  (200, {})

    1. No reply: 204.
    2. A batch: 200 — each of its replies speaks for itself.
    3. An error whose reason is a limit (`STATUS_BY_REASON`): 413 or 415.
    4. An unauthenticated error: 401, with the challenges of the surface's buses for that
       refusal — rebuilt from the error's `data` — when they have any.
    Final: 200 — a result, or any other JSON-RPC error.
    """
    if reply is None:
        return 204, {}
    if not isinstance(reply, dict):
        return 200, {}
    error = reply.get("error") or {}
    data = error.get("data") or {}
    status = STATUS_BY_REASON.get(data.get("reason", "")) if isinstance(data, dict) else None
    if status is not None:
        return status, {}
    if error.get("code") == UNAUTHENTICATED:
        served = surface if isinstance(surface, RpcSurface) else RpcSurface(surface)
        challenges = security.challenges(
            served.bounded_contexts(), Unauthenticated.from_error_body(data)
        )
        return 401, {"www-authenticate": ", ".join(challenges)} if challenges else {}
    return 200, {}
