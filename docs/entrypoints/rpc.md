# JSON-RPC

The JSON-RPC gateway publishes declared use cases of one or more buses as
[JSON-RPC 2.0](https://www.jsonrpc.org/specification) methods named `{namespace}.{operation}`,
served over HTTP `POST /rpc` and described by one [OpenRPC 1.4](https://spec.open-rpc.org/)
document. Every call runs the bus, so the same guards hold as on every other wire.

## The problem

An online store sells the same stock a physical shop sells. Its checkout, written in
TypeScript, reserves units when a customer pays, reads stock levels for the product page, and
sends several of those calls per page load. The operations are actions, not resources:
"reserve three units of SKU-7" does not map cleanly onto `PUT /stock/SKU-7`.

A hand-rolled `/rpc` endpoint is the usual answer. It branches on a `method` string, reads
`params` positionally in some calls and by name in others, and invents an error format per
operation. The checkout team learns the method list from a wiki page that is always one release
behind. A batch of 10,000 calls is accepted and runs. A request without an `id` is answered
anyway, or worse, its failure is swallowed and the reservation silently does not happen while
the client believes it was a fire-and-forget success.

## The engineering concept

JSON-RPC 2.0 is a stateless remote procedure call protocol. A request object carries
`jsonrpc: "2.0"`, a `method`, optional `params` (by name as an object, or by position as an
array) and an `id`. A request without `id` is a **notification**: the server runs it and never
answers. An array of requests is a **batch**, answered by an array. A failure is an error object
with `code`, `message` and optional `data`. Codes from -32768 to -32000 are reserved for the
protocol, and method names beginning with `rpc.` are reserved for its extensions.

It is the transport form of the [Remote Procedure Invocation](https://www.enterpriseintegrationpatterns.com/patterns/messaging/EncapsulatedSynchronousIntegration.html)
pattern from Hohpe and Woolf's *Enterprise Integration Patterns*. OpenRPC adds what the
protocol lacks: a machine-readable document of every method, its params, result and errors,
answered by the method [`rpc.discover`](https://spec.open-rpc.org/#service-discovery-method),
from which clients and documentation are generated. MCP is itself built on JSON-RPC 2.0.

## How the industry solves it, and the alternatives

| Approach | What it gives | What it costs |
|---|---|---|
| A hand-written `/rpc` route | Full control | Dispatch, validation, batches, notifications and errors re-implemented, usually partially |
| Python dispatch libraries (`jsonrpcserver`, `json-rpc`) | Correct envelope handling | No discovery document; the method is a second definition of the use case |
| FastAPI JSON-RPC plugins | JSON-RPC inside a FastAPI app | Methods advertised as REST POST routes in OpenAPI, which describes them wrongly |
| REST with OpenAPI | Resources, caching, every HTTP tool | Actions forced into resources; no batches; no single-call-per-operation shape |

## How Sincpro does it, and why

**One operation, many wires.** `@rpc()` is a declaration on the Feature, beside `@grpc()`,
`@mcp()` or `@rest.post(...)`. The gateway derives the method from the typed registration and
every method calls `sales(dto)`. The checkout, an MCP agent and a gRPC terminal that call the same
operation get the same validation, permissions, idempotency and tenant scoping.

**Declared, not registered.** In `Exposure.DECLARED`, the default, only use cases bound with
`@rpc()` or `gateway.bind(Command, RpcBinding(...))` are methods, and only they appear in the
document. `Exposure.CATALOG` publishes every use case under the same names and logs each.
`@internal` keeps one off every wire.

**Names derived, versioned in the namespace.** The method is `{namespace}.{operation}`. The
namespace is the context's group, its alias by default, in snake_case;
`group(sales, version="v2")` makes it `sales.v2`. The operation is the DTO without `Command` or
`Query`, in snake_case: `CommandReserveStock` is `reserve_stock`. `@rpc("sales.stock.get")` is
the whole name and is not prefixed. The layer is in no name, so promoting a Feature to an
ApplicationService renames nothing a client calls. The build refuses a name that is not dotted
snake_case with at least two segments, a name under `rpc.`, an alias `rpc`, and two operations
answering one name.

**By name only.** `params` is an object whose members are the DTO's fields, the same shape as
MCP arguments and gRPC `Struct` fields. Every method is published `paramStructure: "by-name"`. An
array answers `-32602` with reason `PARAMS_BY_POSITION`, because a positional contract breaks
silently the day a field is inserted.

**Context beside params, never inside.** The gateway reads one member the specification does
not define: `context`, a sibling of `params`, so it never collides with a DTO field. Its keys
open as the use case's `self.context`. The same values arrive from HTTP headers:
`X-Correlation-Id`, `X-Causation-Id`, `X-Execution-Id`, `traceparent`, `baggage` and
`sincpro-context`. The body's `context` wins over the headers. Who is calling is never read from
`context`; it comes from the request's credentials. The OpenRPC document publishes the member as
the `x-sincpro-context` extension.

**Errors whose `data` is the contract.** A code alone is not a contract: codes above -32000 mean
other things in other APIs. Every error's `data` carries the
[`Problem`](../core/failures.md#failure-classification) every wire tells: `kind`, `reason`,
`retryable`, `next_step` and `guidance`, the `trace_id` it failed in, plus what the error
discloses (`message`, `errors`, `method`, `limit`). A client switches on `data.reason` and
`data.next_step`. An internal failure answers `-32603` with reason `INTERNAL_ERROR`, the trace to
look it up by, and nothing of the exception.

**Notifications run, and are never answered.** A request without `id` runs the use case and
answers nothing, even when it fails, as the specification requires. Alone it is HTTP 204. A
client that needs to know the outcome sends an `id`.

**Batches are bounded.** A batch over `max_batch_size` (50) is one `-32600` with reason
`BATCH_TOO_LARGE`, and nothing runs. Within the limit each item is answered on its own, run one
after another in the order sent; an invalid item gets its own `-32600`. A body over
`max_body_bytes` (1 MiB) is refused 413 before it is read; a body sent as anything but
`application/json` or `application/json-rpc` is refused 415.

**HTTP is only the carrier.** A JSON-RPC answer, error or not, is HTTP 200. The exceptions are
204 when nothing is answered, 413 and 415 for the limits, and 401 with `WWW-Authenticate` for a
lone request refused as unauthenticated, so an HTTP client's own login flow triggers.

**The document is generated, not written.** `rpc.discover` and `GET /openrpc.json` answer the
same OpenRPC 1.4 document, tagged with an `ETag`. Each method carries its params from the DTO's
schema, its `result` from the declared response type, the error codes it can answer by `$ref`
to `components.errors`, and the framework's facts: `x-sincpro-context`, `x-sincpro-dto`,
`x-sincpro-requires` or `x-sincpro-access: open`, `x-idempotent` (a read, or
`@idempotency.once`), and `deprecated` with `x-sunset`. What several methods share is written once
under `components.schemas`, each class under one name
([one name, one class](contracts.md#how-sincpro-does-it-and-why)).

**Off the event loop.** Each call runs on the async threads of the bus that answers it, so a
blocking `execute` never stalls the ASGI server.

**One call path, three ways in.** `app()` and `routes()` serve it. `handle(payload)` answers in
process. `dispatch(surface, body, credentials, headers)` is the same path for a route written
under any other web framework; the gateway's own route calls it too.

```mermaid
sequenceDiagram
    participant C as Checkout (TypeScript)
    participant R as POST /rpc (Starlette)
    participant D as dispatch
    participant Bus as BoundedContext
    participant F as Feature

    C->>R: [{id 1, sales.stock.get}, {id 2, sales.reserve_stock}, {notification}]
    R->>R: Content-Type, body size, parse
    R->>D: batch within max_batch_size
    loop each request, in order, on its bus's async thread
        D->>D: valid Request object? context merged over headers
        D->>Bus: sales(DTO from params) with the request's credentials
        Bus->>F: execute(dto)
        alt answered
            F-->>D: result
        else refused
            F-->>D: DomainError, answered as code + data
        end
    end
    D-->>R: replies without the notification's
    R-->>C: 200 [{id 1, result}, {id 2, error}]
```

## Executable example

The `rpc` extra brings Starlette. The example serves the gateway's ASGI app through Starlette's
in-process test client; no port is opened.

### The bounded context

```python
from starlette.testclient import TestClient

from sincpro_framework import DataTransferObject, Feature, ReadOnly, BoundedContext, entrypoints
from sincpro_framework.ddd import DomainError
from sincpro_framework.entrypoints.adapters.rpc import dispatch, http_status

sales = BoundedContext("sales", log_after_execution=False)
STOCK = {"SKU-7": 5}


class OutOfStock(DomainError):
    """Not enough units to reserve."""


class CommandReserveStock(DataTransferObject):
    sku: str
    units: int


class Reserved(DataTransferObject):
    sku: str
    left: int
    channel: str


class QueryStock(ReadOnly):
    sku: str


class Stock(DataTransferObject):
    sku: str
    units: int


@sales.feature(CommandReserveStock)
@entrypoints.rpc()
class ReserveStock(Feature):
    """Reserve units of a product for an order."""

    def execute(self, dto: CommandReserveStock) -> Reserved:
        if dto.units > STOCK[dto.sku]:
            raise OutOfStock(f"{dto.sku} has {STOCK[dto.sku]} units")
        STOCK[dto.sku] -= dto.units
        return Reserved(sku=dto.sku, left=STOCK[dto.sku], channel=self.context.get("channel", ""))


@sales.feature(QueryStock)
@entrypoints.rpc("sales.stock.get")
class StockLevel(Feature):
    """Read the units on hand."""

    def execute(self, dto: QueryStock) -> Stock:
        return Stock(sku=dto.sku, units=STOCK[dto.sku])
```

### The surface and its document

```python
gateway = entrypoints.RpcGateway({"sales": sales})

assert sorted(gateway.methods()) == ["sales.reserve_stock", "sales.stock.get"]
assert gateway.addresses()["sales.CommandReserveStock"] == {"method": "sales.reserve_stock"}

document = gateway.discover()
assert document["openrpc"] == "1.4.0"
assert [method["name"] for method in document["methods"]][0] == "rpc.discover"
reserve = next(m for m in document["methods"] if m["name"] == "sales.reserve_stock")
assert reserve["paramStructure"] == "by-name"
assert reserve["x-sincpro-access"] == "open"
assert reserve["x-idempotent"] is False
assert reserve["result"]["schema"]["required"] == ["sku", "left", "channel"]
stock_get = next(m for m in document["methods"] if m["name"] == "sales.stock.get")
assert stock_get["x-idempotent"] is True                     # a read: a retry is safe
assert document["x-sincpro-limits"] == {"maxBatchSize": 50, "maxBodyBytes": 1048576}
```

### Calls over HTTP

One call with `context`, then a batch that mixes a read, a domain refusal, a positional call, an
unknown method and a notification.

```python
http = TestClient(gateway.app())

one = http.post(
    "/rpc",
    json={
        "jsonrpc": "2.0",
        "id": 1,
        "method": "sales.reserve_stock",
        "params": {"sku": "SKU-7", "units": 1},
        "context": {"channel": "web"},
    },
)
assert one.status_code == 200
assert one.json() == {
    "jsonrpc": "2.0",
    "id": 1,
    "result": {"sku": "SKU-7", "left": 4, "channel": "web"},
}

batch = http.post(
    "/rpc",
    json=[
        {"jsonrpc": "2.0", "id": 2, "method": "sales.stock.get", "params": {"sku": "SKU-7"}},
        {"jsonrpc": "2.0", "id": 3, "method": "sales.reserve_stock",
         "params": {"sku": "SKU-7", "units": 9}},
        {"jsonrpc": "2.0", "id": 4, "method": "sales.reserve_stock", "params": ["SKU-7", 1]},
        {"jsonrpc": "2.0", "id": 5, "method": "sales.cancel_order"},
        {"jsonrpc": "2.0", "method": "sales.reserve_stock", "params": {"sku": "SKU-7", "units": 1}},
    ],
)
assert batch.status_code == 200
replies = {reply["id"]: reply for reply in batch.json()}
assert set(replies) == {2, 3, 4, 5}                          # the notification is not answered
assert replies[2]["result"] == {"sku": "SKU-7", "units": 4}
assert replies[3]["error"]["code"] == -32010
assert replies[3]["error"]["data"]["reason"] == "OUT_OF_STOCK"
assert replies[3]["error"]["data"]["next_step"] == "do_not_retry"
assert replies[3]["error"]["data"]["message"] == "SKU-7 has 4 units"
assert replies[4]["error"]["data"]["reason"] == "PARAMS_BY_POSITION"
assert replies[5]["error"]["code"] == -32601
assert STOCK["SKU-7"] == 3                                    # the notification ran
```

### Protocol refusals and HTTP statuses

```python
notification = http.post(
    "/rpc",
    json={"jsonrpc": "2.0", "method": "sales.reserve_stock", "params": {"sku": "SKU-7", "units": 1}},
)
assert notification.status_code == 204 and notification.content == b""

invalid = http.post(
    "/rpc", json={"jsonrpc": "2.0", "id": 6, "method": "sales.reserve_stock",
                  "params": {"sku": "SKU-7"}},
)
assert invalid.json()["error"]["code"] == -32602
assert invalid.json()["error"]["data"]["errors"][0]["loc"] == ["units"]

not_json = http.post("/rpc", content=b"{oops", headers={"content-type": "application/json"})
assert not_json.json()["error"]["code"] == -32700

wrong_type = http.post("/rpc", content=b"{}", headers={"content-type": "text/plain"})
assert wrong_type.status_code == 415

empty_batch = http.post("/rpc", json=[])
assert empty_batch.json()["error"]["data"]["reason"] == "EMPTY_BATCH"

published = http.get("/openrpc.json")
assert published.json() == document
cached = http.get("/openrpc.json", headers={"if-none-match": published.headers["etag"]})
assert cached.status_code == 304
```

### In process, and from a route of your own

`handle` answers without HTTP: a worker or a test. `dispatch` and `http_status` are what a route
under another web framework calls; they are the gateway's own route's path.

```python
in_process = gateway.handle(
    {"jsonrpc": "2.0", "id": 7, "method": "sales.stock.get", "params": {"sku": "SKU-7"}}
)
assert in_process == {"jsonrpc": "2.0", "id": 7, "result": {"sku": "SKU-7", "units": 2}}

surface = gateway.build()                                    # validated once, at startup
raw_body = b'{"jsonrpc": "2.0", "id": 8, "method": "sales.stock.get", "params": {"sku": "SKU-7"}}'
reply = dispatch(surface, raw_body, headers={"X-Correlation-Id": "order-991"})
assert reply["result"] == {"sku": "SKU-7", "units": 2}
assert http_status(surface, reply) == (200, {})
assert http_status(surface, None) == (204, {})
```

### Serving it

```text
gateway.run(host="0.0.0.0", port=8080)            # uvicorn: POST /rpc, GET /openrpc.json,
                                                  # GET /healthz, GET /readyz, GET /client-contract/{alias}.json
app = gateway.app(middleware=[Middleware(CORSMiddleware, allow_origins=["https://shop.example.com"])])
Starlette(routes=[*gateway.routes(), *other_gateway.routes()])
```

CORS belongs to the origin a browser talks to, not to the `method` inside a body. Two sets of
methods with different browser policies are two gateways, each with its own `middleware=`,
mounted at different paths.

## Reference

### Gateway

| Symbol | Role |
|---|---|
| `RpcGateway(bounded_contexts, layers=, title="sincpro-rpc", version="1.0.0", max_batch_size=50, max_body_bytes=1 MiB, exposure=Exposure.DECLARED, port=None)` | The declared surface of one or more buses as JSON-RPC methods. With `port` (a `JsonRpcWire`), title, version and limits are the port's and refused here. |
| `.add(alias, bounded_context=None, include=, exclude=, wrap=)` | Publish one; the alias starts with a letter and is not `rpc`. |
| `.group(sales, namespace=, version=)` | The namespace, and a breaking version appended to it. |
| `.override(Command, name=)` / `.bind(Command, RpcBinding(...))` | Shape a binding / publish one without a decorator. |
| `.surface()`, `.manifest()`, `.verify()`, `.addresses()` | The resolved surface, its inventory (`name` is the method), the reasons it would be refused, `{"method": name}` per Command. |
| `.build()` | The `RpcSurface` served: methods, limits, document. Built once per resolution. |
| `.methods()` | Each published method by name. |
| `.discover()` | The OpenRPC 1.4 document. |
| `.handle(payload, context=None, credentials=None)` | In process, no HTTP. |
| `.routes(rpc_path="/rpc", discover_path="/openrpc.json", health_path="/healthz", ready_path="/readyz", contract_path="/client-contract")` | Starlette routes; a path of `None` drops that route. |
| `.app(middleware=, routes=, lifespan=, health_path=, ready_path=, contract_path=, **starlette_kwargs)` | A Starlette ASGI app of those routes. |
| `.run(host="127.0.0.1", port=8080, **kwargs)` | uvicorn on `app()`. |
| `.is_healthy()`, `.readiness` | The liveness check; the readiness checks. See [readiness](readiness.md). |

### Wire pieces (`sincpro_framework.entrypoints.adapters.rpc`)

| Symbol | Role |
|---|---|
| `JsonRpcWire(title=, version=, max_batch_size=, max_body_bytes=)` | Naming (`namespace_of`, `operation_of`), validation, `build`. Subclass it to name differently. |
| `RpcSurface` | What is served: `methods`, limits, `document`. |
| `dispatch(surface, payload, credentials=None, headers=None, context=None)` | One body answered: `bytes` is size-checked then parsed; the reply, or `None` when nothing is answered. |
| `http_status(surface, reply)` | `(status, headers)` for the reply. |
| `is_json_media_type(content_type)` | The 415 check. |
| `operation_name(dto_name)` | `CommandReserveStock` to `reserve_stock`. |

### Declaration

| `@rpc(...)` argument | Effect |
|---|---|
| `name` | The whole method name, not prefixed by the namespace |
| `deprecated` | `True` or a `Deprecation`: `deprecated` and `x-sunset` in the document |

### Error codes

| Code | `message` | `data.kind` | Raised by |
|---|---|---|---|
| `-32700` | Parse error | `invalid` | The body is not JSON or not UTF-8 |
| `-32600` | Invalid Request | `invalid` | Not a Request object, a wrong `id` type, `jsonrpc` other than `"2.0"`, an empty or oversized batch, a `context` that is not an object, a limit (`BODY_TOO_LARGE`, `UNSUPPORTED_MEDIA_TYPE`) |
| `-32601` | Method not found | `not_found` | No such method; `data.method` names it |
| `-32602` | Invalid params | `invalid` | The DTO did not validate (`data.errors`), or params by position |
| `-32001` | Unauthenticated | `unauthenticated` | `Unauthenticated`; a lone request is also HTTP 401 |
| `-32003` | Permission denied | `permission_denied` | `PermissionDenied` |
| `-32004` | Not found | `not_found` | An error declaring `FailureKind.NOT_FOUND` |
| `-32009` | Conflict | `conflict` | `StaleAggregate`, `DuplicateAggregate` |
| `-32029` | Try again later | `in_progress`, `exhausted` | `AlreadyInProgress`; an error declaring `FailureKind.EXHAUSTED` |
| `-32022` | Idempotency key reused | `key_reused` | `KeyReused` |
| `-32010` | Domain error | `domain` | Any other `DomainError`; its text in `data.message` |
| `-32000` | Unavailable | `unavailable` | `ServiceUnavailableError`, or an error declaring it |
| `-32024` | Unknown outcome | `unknown_outcome` | `OutcomeUnknownError`: it may have run |
| `-32603` | Internal error | `internal` | Anything else; nothing of it is told |

Every `data` carries `kind`, `reason`, `retryable`, `next_step` and `guidance`; `retry_after`
(seconds) when waiting helps, `trace_id` when the call is traced. The document publishes the catalogue once in
`components.errors` and the shape of `data` as `components.schemas.ErrorData`.

### Requests and answers

| Request | Answer |
|---|---|
| A call with `id` (string, number or `null`) | One response with the same `id` |
| A notification (no `id`) | Runs; never answered, even on failure; alone, HTTP 204 |
| An invalid Request object without `id` | Answered `-32600`: it is not a notification |
| A batch within the limit | Each item answered on its own, in order; notifications left out |
| A batch of only notifications | Nothing; HTTP 204 |
| `rpc.discover` | The OpenRPC document |

## What it does not do, and known limits

- It speaks JSON-RPC over HTTP POST only: no WebSocket, no server-to-client calls.
- `context` is a framework extension. Another JSON-RPC server ignores it or refuses the request.
- A notification's failure never reaches the client. An internal failure is still logged with
  its traceback on the server.
- A DTO with a `bytes` field gets no method: JSON carries no bytes.
- Batch items run one after another, not in parallel; a slow item delays the ones after it.
- MCP is also JSON-RPC: serve the MCP gateway on its own path, never on this gateway's `/rpc`.

[JSON-RPC gateway](../../sincpro_framework/entrypoints/entrypoint/rpc.py) ·
[Wire and dispatch](../../sincpro_framework/entrypoints/adapters/rpc/wire.py) ·
[Protocol and OpenRPC](../../sincpro_framework/entrypoints/adapters/rpc/jrpc.py) ·
[Error catalogue](../../sincpro_framework/entrypoints/adapters/rpc/errors.py) ·
[Starlette serving](../../sincpro_framework/entrypoints/adapters/rpc/serving.py) ·
[JSON-RPC tests](../../tests/entrypoints/adapters/rpc/) ·
[Specification conformance](../../tests/entrypoints/adapters/rpc/test_jsonrpc_conformance.py) ·
[Declared exposure](README.md#exposure) · [Public contracts](contracts.md) ·
[MCP](mcp.md) · [gRPC](grpc.md)
