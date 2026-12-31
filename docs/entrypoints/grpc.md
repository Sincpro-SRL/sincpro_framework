# gRPC

The gRPC gateway publishes declared use cases of one or more buses as unary gRPC methods on
[grpcio](https://grpc.github.io/grpc/python/). Names follow Google's API Improvement Proposals,
the payload is `google.protobuf.Struct`, discovery is server reflection plus a `Describe`
method, and every failure is a `google.rpc.Status` with `ErrorInfo`. Each call runs the bus, so
the same guards hold as on every other wire.

## The problem

A retail chain has 300 point-of-sale terminals. Their firmware is written in Go, and each sale
calls the payments service to charge a card. The terminal team wants generated, typed
stubs, HTTP/2 connections that stay open, and a deadline on every call: a customer waits at
the till for at most two seconds.

The usual first version is a `.proto` written by hand and a servicer per method. Each message
repeats the DTO's fields with field numbers someone must keep stable. Each servicer maps
exceptions to status codes its own way; one answers `UNKNOWN` with a Python traceback in the
message. One servicer calls the repository directly and skips the bus's permission check.

Two operational failures follow. A charge whose caller already gave up still runs, so the
customer pays twice when the terminal retries. And during a rolling deploy the load balancer
keeps sending calls to a pod that is shutting down, because health never said otherwise.

## The engineering concept

[gRPC](https://grpc.io/docs/what-is-grpc/core-concepts/) is a remote procedure call framework
over HTTP/2 with [Protocol Buffers](https://protobuf.dev/) as its interface language. A unary
method takes one message and answers one. Every call carries a
[deadline](https://grpc.io/docs/guides/deadlines/) and metadata, and ends in a
[status code](https://grpc.io/docs/guides/status-codes/). The
[richer error model](https://grpc.io/docs/guides/error/#richer-error-model) carries a
`google.rpc.Status` with typed details (`ErrorInfo`, `BadRequest`, `PreconditionFailure`,
`RetryInfo`), standardized in [AIP-193](https://google.aip.dev/193).
[Server reflection](https://github.com/grpc/grpc/blob/master/doc/server-reflection.md) lets
tools such as `grpcurl` discover services at runtime. The
[health checking protocol](https://github.com/grpc/grpc/blob/master/doc/health-checking.md)
answers `SERVING` or `NOT_SERVING` per service, which Kubernetes probes natively.

Google's AIPs name packages with a major version ([AIP-185](https://google.aip.dev/185)) and lay
files out by package ([AIP-191](https://google.aip.dev/191)): `billing.v1`,
`billing/v1/billing.proto`.

## How the industry solves it, and the alternatives

| Approach | What it gives | What it costs |
|---|---|---|
| grpcio with `protoc`-generated stubs and hand-written servicers | Typed messages end to end; the canonical way | Each field numbered and kept by hand; each servicer maps errors and context itself |
| Schema-first with [Buf](https://buf.build/docs/) | Lint and breaking-change detection on the `.proto` | The `.proto` is a second source of truth beside the domain DTOs |
| Transcoding (gRPC-Gateway, Envoy) | REST and gRPC from one `.proto` | Another component in the path; HTTP annotations in the proto |
| A REST API instead | JSON, OpenAPI, every HTTP client | No HTTP/2 multiplexing by default, no deadline propagation, no generated stubs for free |

The cost these share is that the method and the use case are written twice, and the
correspondence between them is kept by review.

## How Sincpro does it, and why

**One operation, many wires.** `@grpc()` is a declaration on the Feature, beside `@rpc()`,
`@mcp()` or `@rest.post(...)`. The gateway derives the method from the typed registration and
every method calls `payments(dto)`. Access control, idempotency, caching, tenancy, the span and
error reporting apply because the bus applies them, not because a servicer remembered to.

**Declared, not registered.** In `Exposure.DECLARED`, the default, only use cases bound with
`@grpc()` or `gateway.bind(Command, GrpcBinding(...))` are methods. `Exposure.CATALOG` publishes
every use case under the same names and logs each. `@internal` keeps one off every wire.

**AIP names, no layer.** The path is `/{package}.{Service}/{Method}`. The package is the alias
and a major version, `payments.v1`; `group(payments, version="v2")` or `group(payments, package=...)`
changes it. The service is the alias in PascalCase, `PaymentsService`; `@grpc(service=...)` splits
a context into several. The method is the DTO without `Command` or `Query`, in PascalCase:
`CommandChargeCard` is `ChargeCard`. Whether the handler is a Feature or an ApplicationService
is in no name, so promoting one to the other renames nothing a client generated. Two use cases
that answer one path fail the build. A method on one of the framework's own services
(`sincpro.Introspection`, `sincpro.Contexts`, health, reflection) fails the build.

**`Struct`, not a generated message per DTO.** A typed message needs field numbers that never
change. A Pydantic DTO has no such registry: inserting a field would renumber every field after
it, and proto3 does not carry names on the wire, so a deployed client would silently read the
old number into the new field. The wire therefore carries names: `Struct` is
`map<string, Value>`, the same compatibility contract JSON-RPC and the DTO itself have. Field
types are still published, as each DTO's JSON Schema in `Describe`. No `protoc` runs at
startup: methods are generic handlers, described to reflection from a descriptor pool built
from the catalog.

**What `Struct` implies.** Field names travel verbatim, in snake_case. A `Struct` has one number
type, a double: `amount_cents: int` arrives as `2500.0`, and Pydantic narrows it back on the way
in (a fractional value fails validation). An integer in the response reaches the client as a
double. A `Struct` has no bytes type, so a DTO with a `bytes` field gets no method.

**Context travels as metadata.** The payload is the DTO's fields only.

| Metadata | Becomes |
|---|---|
| `x-correlation-id`, `x-causation-id`, `x-execution-id` | The execution identity |
| `traceparent`, `tracestate` | The OpenTelemetry parent of the handler's span |
| `sp-ctx-<key>` | `context["<key>"]`: tenant, user, channel, any key the bus reads |
| The call's deadline (`grpc-timeout`) | `context["deadline"]`, epoch seconds; absent when the caller set none |

**A call past its deadline never runs.** When the handler is reached after the caller's deadline,
the call answers `DEADLINE_EXCEEDED` and the bus is not called: its caller gave up, and a charge
nobody waits for is a charge nobody sees. An adapter the Feature calls bounds its own timeout by
`context["deadline"] - time.time()`.

**Rich errors, one classification.** Every failure is answered with `abort_with_status`: a code,
a message and a `google.rpc.Status` in `grpc-status-details-bin` that generated clients in Go,
Java, TypeScript and Python (`grpcio-status`) decode. The kind is the
[classification every wire shares](../core/failures.md#failure-classification). `ErrorInfo` is
always present: `reason` is the stable UPPER_SNAKE a client switches on, `domain` the served
package, and `metadata` carries `kind`, `next_step`, `guidance` and, when the call is traced,
`trace_id`. `INTERNAL` carries `"Internal error"` and nothing of the exception: its text goes to
the log, under that trace.

**Operable by default.** `grpc.health.v1.Health` answers per service. On SIGTERM or SIGINT,
`run()` turns every service `NOT_SERVING` first, then drains in-flight calls for `grace`
seconds. The server admits `2 × max_workers` concurrent calls and answers `RESOURCE_EXHAUSTED`
beyond that, instead of queueing until every caller's deadline fires. Connections are closed
gracefully after 300 seconds so a rolling deploy spreads clients to new pods. Keepalive pings
detect peers a load balancer dropped silently. Messages over 4 MiB are refused
`RESOURCE_EXHAUSTED` before the use case runs.

**A thread pool, not `grpc.aio`.** `execute` blocks, and the request context is a `ContextVar`
the handler enters in its own worker thread.

**Three levels of control.** `run()` or `server()` build everything. `handlers()` hands the
generic handlers to a server the project owns, and `interceptors=` adds the project's own.
Full control is a hand-written servicer, generated from the project's own `.proto`, that calls
`bus_call(context, bus, dto, to_response)`. It runs the same path a generated method runs: the
same metadata, credentials, deadline check, bus call and rich status. `mount(server,
reflection_extra=[pb2.DESCRIPTOR])` adds the gateway's services and one reflection over both.

```mermaid
sequenceDiagram
    participant T as POS terminal (Go stub)
    participant S as grpcio server
    participant W as gRPC wire
    participant Bus as BoundedContext
    participant F as Feature

    T->>S: /payments.v1.PaymentsService/ChargeCard (Struct, metadata, deadline)
    S->>S: admission (maximum_concurrent_rpcs), message size
    S->>W: generic handler
    W->>W: metadata to context, credentials, deadline to context
    alt deadline already passed
        W-->>T: DEADLINE_EXCEEDED, the bus never runs
    else in time
        W->>Bus: payments(CommandChargeCard) in this worker thread
        Bus->>F: execute(dto)
        alt answered
            F-->>Bus: response DTO
            Bus-->>W: dict
            W-->>T: OK, Struct
        else refused
            F-->>Bus: DomainError
            W-->>T: FAILED_PRECONDITION + google.rpc.Status (ErrorInfo, PreconditionFailure)
        end
    end
```

## Addressing and TLS

The public gateway binds a `host:port`. With `credentials=grpc.ssl_server_credentials(...)` the
port serves TLS; without them it is plaintext, which is for localhost and for a mesh that
terminates TLS in front of the process. `GrpcClient(target, credentials)` dials the same way:
plaintext without credentials, TLS with `grpc.ssl_channel_credentials()`.

Context-to-context calls between Sincpro services use a different door, remote execution's
`/sincpro.Contexts/Execute`, which this gateway never serves. Its addresses carry the scheme:
`grpc://billing:50051` is plaintext and `grpcs://billing.internal:443` is TLS (`Scheme.GRPCS`),
with the host's certificate verified against the system roots, or the file
`GRPC_DEFAULT_SSL_ROOTS_FILE_PATH` names. See [remote bounded contexts](remote-contexts.md).

## Executable example

Install the `grpc` extra. The example serves on an ephemeral loopback port and calls through the
framework's dict-in, dict-out client.

### The bounded context

```python
import grpc
from google.rpc import error_details_pb2
from grpc_health.v1 import health_pb2, health_pb2_grpc
from grpc_reflection.v1alpha import reflection_pb2, reflection_pb2_grpc
from grpc_status import rpc_status

from sincpro_framework import DataTransferObject, Feature, ReadOnly, BoundedContext, entrypoints
from sincpro_framework.ddd import DomainError
from sincpro_framework.entrypoints.adapters.grpc.client import GrpcClient

payments = BoundedContext("payments", log_after_execution=False)
CHARGED = {"T-1": 0}


class CardDeclined(DomainError):
    """The issuer refused the charge."""


class CommandChargeCard(DataTransferObject):
    terminal_id: str
    amount_cents: int


class Charged(DataTransferObject):
    terminal_id: str
    amount_cents: int
    tenant: str


class QueryTerminal(ReadOnly):
    terminal_id: str


class Terminal(DataTransferObject):
    terminal_id: str
    charged_cents: int


@payments.feature(CommandChargeCard)
@entrypoints.grpc()
class ChargeCard(Feature):
    """Charge a card presented at a point-of-sale terminal."""

    def execute(self, dto: CommandChargeCard) -> Charged:
        if dto.amount_cents > 100_000:
            raise CardDeclined("the issuer declined a charge over the terminal limit")
        CHARGED[dto.terminal_id] += dto.amount_cents
        return Charged(
            terminal_id=dto.terminal_id,
            amount_cents=dto.amount_cents,
            tenant=self.context.get("tenant_id", ""),
        )


@payments.feature(QueryTerminal)
@entrypoints.grpc(service="TerminalReadService")
class TerminalTotals(Feature):
    """Read what a terminal charged today."""

    def execute(self, dto: QueryTerminal) -> Terminal:
        return Terminal(terminal_id=dto.terminal_id, charged_cents=CHARGED[dto.terminal_id])
```

### The surface and its contract

The paths, the manifest and the exported `.proto` come from the same resolution. No server is
needed to read them.

```python
gateway = entrypoints.GrpcGateway([payments])

assert sorted(gateway.methods()) == [
    "/payments.v1.PaymentsService/ChargeCard",
    "/payments.v1.TerminalReadService/Terminal",
]
assert {entry.name: entry.kind for entry in gateway.manifest()} == {
    "/payments.v1.PaymentsService/ChargeCard": "features.command",
    "/payments.v1.TerminalReadService/Terminal": "features.query",
}
contract = gateway.proto_files()["payments/v1/payments.proto"]
assert "package payments.v1;" in contract
assert "rpc ChargeCard(google.protobuf.Struct) returns (google.protobuf.Struct);" in contract
```

### Calls, context and rich errors

```python
CHARGE = "/payments.v1.PaymentsService/ChargeCard"


def error_details(error):
    """The typed details of a google.rpc.Status, by message name."""
    found = {}
    for detail in rpc_status.from_call(error).details:
        for message_type in (
            error_details_pb2.ErrorInfo,
            error_details_pb2.PreconditionFailure,
            error_details_pb2.BadRequest,
        ):
            if detail.Is(message_type.DESCRIPTOR):
                message = message_type()
                detail.Unpack(message)
                found[message_type.__name__] = message
    return found


server = gateway.server(max_workers=2)
port = server.add_insecure_port("127.0.0.1:0")
server.start()
client = GrpcClient(f"127.0.0.1:{port}")

charged = client.call(
    CHARGE, {"terminal_id": "T-1", "amount_cents": 2500}, context={"tenant_id": "acme"}
)
assert charged == {"terminal_id": "T-1", "amount_cents": 2500, "tenant": "acme"}
assert isinstance(charged["amount_cents"], float)        # Struct numbers are doubles

try:
    client.call(CHARGE, {"terminal_id": "T-1", "amount_cents": 500_000})
except grpc.RpcError as error:
    assert error.code() == grpc.StatusCode.FAILED_PRECONDITION
    details = error_details(error)
    assert details["ErrorInfo"].reason == "CARD_DECLINED"
    assert details["ErrorInfo"].domain == "payments.v1"
    assert details["ErrorInfo"].metadata["next_step"] == "do_not_retry"
    assert details["PreconditionFailure"].violations[0].subject == "CommandChargeCard"
else:
    raise AssertionError("a charge over the limit must be declined")

try:
    client.call(CHARGE, {"terminal_id": "T-1"})
except grpc.RpcError as error:
    assert error.code() == grpc.StatusCode.INVALID_ARGUMENT
    [violation] = error_details(error)["BadRequest"].field_violations
    assert violation.field == "amount_cents"
else:
    raise AssertionError("a missing amount must fail validation")

totals = client.call("/payments.v1.TerminalReadService/Terminal", {"terminal_id": "T-1"})
assert totals == {"terminal_id": "T-1", "charged_cents": 2500}
```

### Discovery, health and drain

Reflection lists what `grpcurl` and Postman see. `Describe` adds each DTO's JSON Schema. Health
answers per service and turns `NOT_SERVING` once the gateway drains.

```python
reflection = reflection_pb2_grpc.ServerReflectionStub(client.channel)
[listing] = reflection.ServerReflectionInfo(
    iter([reflection_pb2.ServerReflectionRequest(list_services="")])
)
assert {service.name for service in listing.list_services_response.service} >= {
    "payments.v1.PaymentsService",
    "payments.v1.TerminalReadService",
    "sincpro.Introspection",
    "grpc.reflection.v1.ServerReflection",
}
charge_method = next(
    method
    for service in client.describe()["services"]
    for method in service["methods"]
    if method["path"] == CHARGE
)
assert charge_method["params"]["required"] == ["terminal_id", "amount_cents"]

health = health_pb2_grpc.HealthStub(client.channel)
asked = health_pb2.HealthCheckRequest(service="payments.v1.PaymentsService")
assert health.Check(asked).status == health_pb2.HealthCheckResponse.SERVING
gateway.drain()                                             # what SIGTERM does first
assert health.Check(asked).status == health_pb2.HealthCheckResponse.NOT_SERVING

client.close()
server.stop(None).wait()
```

### Serving it

```text
gateway.run("0.0.0.0:50051")                                         # until SIGTERM
gateway.run("[::]:443", grpc.ssl_server_credentials([(key, cert)]), grace=10.0)

grpcurl -plaintext localhost:50051 list
grpcurl -plaintext -d '{"terminal_id": "T-1", "amount_cents": 2500}' \
    -H 'sp-ctx-tenant_id: acme' localhost:50051 payments.v1.PaymentsService/ChargeCard
grpc_health_probe -addr=localhost:50051
```

A hand-written servicer on the same path:

```text
from sincpro_framework.entrypoints.adapters.grpc.wire import framework_interceptors

class PaymentsServicer(payments_pb2_grpc.PaymentsServiceServicer):
    def Refund(self, request, context):
        return entrypoints.bus_call(
            context, payments,
            lambda: CommandRefund(charge_id=request.charge_id),
            to_response=lambda refunded: payments_pb2.Refunded(id=refunded.id),
        )

server = grpc.server(futures.ThreadPoolExecutor(8), interceptors=framework_interceptors())
payments_pb2_grpc.add_PaymentsServiceServicer_to_server(PaymentsServicer(), server)
gateway.mount(server, reflection_extra=[payments_pb2.DESCRIPTOR])
```

## Reference

### Gateway

| Symbol | Role |
|---|---|
| `GrpcGateway(bounded_contexts, layers=, title="sincpro-grpc", version="1.0.0", exposure=Exposure.DECLARED, port=None)` | The declared surface of one or more buses as gRPC services. `port` is a `GrpcWire` subclass. |
| `.add(alias, bounded_context=None, include=, exclude=, wrap=)` | Publish one; the alias is a proto package segment (no hyphen, no dot). |
| `.group(payments, package=, version=)` | `payments.v2`, or a package of its own (`acme.payments`); a package ending in `.vN` is taken as it is. |
| `.override(Command, service=, method=)` / `.bind(Command, GrpcBinding(...))` | Shape a binding / publish one without a decorator. |
| `.methods()` | `{path: GrpcMethodSpec}`, validated. |
| `.surface()`, `.manifest()`, `.verify()`, `.addresses()` | The resolved surface, its inventory (`name` is the full path), the reasons it would be refused, `{"method": path}` per Command. |
| `.describe()` | The document `sincpro.Introspection/Describe` answers: services, methods, params and result JSON Schema. |
| `.proto_files()` / `.write_proto_files(directory)` | The `.proto` export, one file per package (`payments/v1/payments.proto`) plus `sincpro.proto`. |
| `.handlers(health_check=None)` | Generic handlers: the services, `Describe`, health. No server, no reflection. |
| `.mount(server, reflection_extra=(), reflection=True, health_check=None)` | Handlers plus one reflection over generated and hand-written services; a hand-written path the gateway also serves is refused. |
| `.server(max_workers=10, interceptors=, options=, reflection=True, health_check=, maximum_concurrent_rpcs=, max_message_bytes=4 MiB, max_connection_age=300.0)` | A `grpc.Server`, no port bound, not started. |
| `.run(address="127.0.0.1:50051", credentials=None, ..., grace=5.0, handle_signals=True)` | Bind, serve, and on SIGTERM/SIGINT turn health `NOT_SERVING`, then drain. |
| `.drain()` | Every service `NOT_SERVING`, for a caller that owns its lifecycle. |
| `.readiness` | The checks health evaluates; `gateway.readiness.add(name, check)`. See [readiness](readiness.md). |
| `bus_call(context, bus, dto, to_response=None, domain=None)` | A hand-written servicer's call on the generated path. `dto` is a Command or a function building it. |
| `framework_interceptors()` (`adapters.grpc.wire`) | The deadline pre-check and a debug call log, for a server of the project's. Never authentication. |
| `GrpcClient(target, credentials=None, options=None)` | Python client without stubs: `call(path, payload, context=, timeout=)`, `describe()`, `close()`. |
| `GrpcWire` (`adapters.grpc`) | Naming: `derive`, `validate`, `build`. Subclass it to name differently. |

### Names

| Element | Rule | Changed by |
|---|---|---|
| package | `{alias}.v{major}`, `v1` by default | `group(payments, version=)`, `group(payments, package=)` |
| service | `{Alias}Service` | `@grpc(service=...)`, `override(Command, service=...)` |
| method | DTO without `Command` / `Query`, PascalCase | `@grpc(method=...)`, `override(Command, method=...)` |
| fields | DTO field names, verbatim | none |

### Status codes

| `FailureKind` | Raised by | gRPC status | Details besides `ErrorInfo` |
|---|---|---|---|
| none | an unknown method | `UNIMPLEMENTED` (grpcio's own answer) | none |
| `INVALID` | DTO or Value Object validation | `INVALID_ARGUMENT`, the validation errors as JSON | `BadRequest`, one violation per field |
| `UNAUTHENTICATED` | `Unauthenticated` | `UNAUTHENTICATED` | trailers `www-authenticate`, `sp-auth-refusal` |
| `PERMISSION_DENIED` | `PermissionDenied` | `PERMISSION_DENIED` | trailer `sp-auth-refusal` |
| `NOT_FOUND` | an error declaring it | `NOT_FOUND` | none |
| `CONFLICT` | `StaleAggregate` / `DuplicateAggregate` | `ABORTED` / `ALREADY_EXISTS` | none |
| `IN_PROGRESS` | `AlreadyInProgress` (idempotency) | `ABORTED` | `RetryInfo` |
| `KEY_REUSED` | `KeyReused` (idempotency) | `FAILED_PRECONDITION` | `PreconditionFailure` |
| `DOMAIN` | any other `DomainError` | `FAILED_PRECONDITION`, its message | `PreconditionFailure`, subject the Command |
| `EXHAUSTED` | an error declaring it | `RESOURCE_EXHAUSTED` | `RetryInfo` |
| `UNAVAILABLE` | `ServiceUnavailableError`, or an error declaring it | `UNAVAILABLE` | `RetryInfo` |
| `UNKNOWN_OUTCOME` | `OutcomeUnknownError` | `DEADLINE_EXCEEDED` | none |
| `INTERNAL` | anything else | `INTERNAL`, `"Internal error"` and nothing else | none |
| none | the caller's deadline passed before the call ran | `DEADLINE_EXCEEDED` | `ErrorInfo` reason `DEADLINE_EXCEEDED` |

`RetryInfo` accompanies the kinds a caller retries unchanged: one second, or the error's
`retry_after`.

### Server defaults

| Setting | Default | Channel option |
|---|---|---|
| Admitted concurrent calls | `2 × max_workers` | `maximum_concurrent_rpcs` |
| Message size, both ways | 4 MiB | `grpc.max_receive_message_length`, `grpc.max_send_message_length` |
| Connection age | 300 s, then 30 s grace | `grpc.max_connection_age_ms`, `grpc.max_connection_age_grace_ms` |
| Keepalive | ping after 60 s idle, dead after 20 s | `grpc.keepalive_time_ms`, `grpc.keepalive_timeout_ms` |
| Client pings without calls | allowed, every 10 s at most | `grpc.keepalive_permit_without_calls`, `grpc.http2.min_recv_ping_interval_without_data_ms` |

An `options=` entry with the same key replaces any of these.

### Framework services on every server

| Service | Answers |
|---|---|
| `grpc.reflection.v1.ServerReflection`, `grpc.reflection.v1alpha.ServerReflection` | The gateway's packages, `sincpro.Introspection` and the files of `reflection_extra` |
| `sincpro.Introspection/Describe` | `gateway.describe()` |
| `grpc.health.v1.Health` | Per service, `""` for the whole server, `NOT_FOUND` for an unknown name |

## What it does not do, and known limits

- Every method is unary. The bus answers one DTO with one response; streaming would be a second
  execution model.
- The `.proto` and reflection describe `Struct` in and `Struct` out. Field-level types live in
  `Describe` and in the [client contract](contracts.md#export), not in protobuf messages.
- Numbers are doubles on the wire, in both directions. A client that needs an integer reads the
  type from the `Describe` schema.
- A DTO with a `bytes` field gets no method. Between Sincpro services, remote execution carries
  `bytes` natively.
- Interceptors from the framework never authenticate. The bus's `AccessControl`, fed by the
  call's metadata and client certificate, is the only guard.
- Without `credentials`, `run()` binds a plaintext port.
- Health `Watch` answers the current status once and ends the stream; it does not push changes.
- Signals are hooked only from the main thread. Off it, `run()` logs once and serves without the
  hook.

[gRPC gateway](../../sincpro_framework/entrypoints/entrypoint/grpc.py) ·
[Names](../../sincpro_framework/entrypoints/adapters/grpc/naming.py) ·
[Describe and .proto export](../../sincpro_framework/entrypoints/adapters/grpc/proto.py) ·
[Wire: Struct, status, reflection](../../sincpro_framework/entrypoints/adapters/grpc/wire.py) ·
[Client](../../sincpro_framework/entrypoints/adapters/grpc/client.py) ·
[Server, health, metadata](../../sincpro_framework/infrastructure/transport/grpc.py) ·
[gRPC tests](../../tests/entrypoints/adapters/grpc/) · [Async execution](../core/async.md) ·
[Declared exposure](README.md#exposure) · [Public contracts](contracts.md) ·
[MCP](mcp.md) · [JSON-RPC](rpc.md)
