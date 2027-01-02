---
name: sincpro-framework-entrypoints
description: Expose a sincpro_framework bounded context over a transport — REST, JSON-RPC 2.0, gRPC, MCP, a queue, or one bounded context hosted by another service. Use whenever a task publishes, serves or mounts it (HTTP routes, RPC methods, gRPC services, MCP tools, a Kafka/RabbitMQ consumer, a context map), or adds declared exposure (@rest/@rpc/@grpc/@mcp/@queue/@internal). Read it before adding a route or endpoint to Features/ApplicationServices that already exist, before writing a FastAPI route by hand, and before uploading a file over HTTP.
---

# sincpro-framework-entrypoints

A `BoundedContext` already knows every DTO it answers and what each means. An entrypoint publishes
that catalog over a transport **without the domain learning about the transport**. They are extras:
`[rest]` (FastAPI), `[rpc]`, `[grpc]`, `[mcp]`, `[faststream]`. A service that only runs a bus
installs none.

Deep docs, in the framework repo (not shipped with the package; this skill stands without them):
`docs/entrypoints/` — `rest.md`, `resources.md`, `rpc.md`, `grpc.md`, `mcp.md`, `queue.md`,
`remote-contexts.md`.

## Context

A service's use cases already live on its buses. Callers outside the process (a browser, another
service, an LLM agent, a broker) need them over a protocol. An entrypoint is the **driving
adapter** of the hexagon: it turns a request into the DTO, calls the bus, and turns the answer or
the failure into the protocol's shape. It holds no business logic and no use cases of its own.
It is not where a use case is defined, composed or adapted. That happens in `services/`.
The wires of this package are the transports above. A program that stays up and runs loops
(`CronGateway`, a poll of a table the project owns) lives in this package
(`sincpro_framework.entrypoints`) but is not a wire: see `sincpro-framework-operations`.
The same gateway installed on a customer's own machine, with its window: `sincpro-framework-desktop`.

## Abstractions

| Term | What it is | Kind | Import |
|---|---|---|---|
| **wire** | One protocol: `rest`, `rpc`, `grpc`, `mcp`, `queue` | name | — |
| **binding** | What a use case declares for one wire: path, verb, status, tool name… One per wire per class | DTO (`RestBinding`, `McpBinding`…) | `sincpro_framework.entrypoints` |
| `@rest.post(...)`, `@mcp()`, `@rpc()`, `@grpc()`, `@queue.consumes(...)` | Record a binding for the handler they decorate. They import no web library | decorator | `sincpro_framework.entrypoints` |
| `@rest.resource("/orders")` | A component (`EntityReads`/`EntityEdits`, `EntityConversation`, an `Interaction`) served at one base: each operation's verb and path from its role — `GET /orders/{id}`, `POST /orders/{id}/messages`, `POST /purchases/{id}/pick` (`docs/entrypoints/resources.md`). A route on the DTO (`@rest.get(...)` on the DTO class, or `api.route(Dto, "GET /x/{id}")`) wins | decorator | `sincpro_framework.entrypoints` |
| `@internal` | Never on any wire, whatever else is declared | decorator | `sincpro_framework.entrypoints` |
| **gateway** | Reads N buses, resolves what is published on its wire, builds what is served | class (`RestGateway`, `RpcGateway`, `GrpcGateway`, `McpGateway`, `QueueGateway`) | `sincpro_framework.entrypoints.<wire>` |
| **mode** (`Exposure`) | What a gateway publishes: `DECLARED` = only use cases with a binding for its wire; `CATALOG` = every use case | enum | `sincpro_framework.entrypoints` |
| **profile** (`Profile`) | How `RestGateway` derives its routes: `RESOURCE` = declared REST paths; `RPC` = every use case, RPC over HTTP | enum | `sincpro_framework.entrypoints` |
| **catalog** | Every use case of one bus, narrowed by `include` / `exclude` / `layers` / `@internal`. The raw material | class `Catalog` | `sincpro_framework.entrypoints.services.catalog` |
| **group** | One bounded context's conventions on a wire: prefix, version, tags, namespace, package | DTO `Group`, set with `gateway.group(billing, ...)` | `sincpro_framework.entrypoints` |
| **operation** | One published use case as facts: alias, Command, handler, schemas, Query or not, access | DTO `Operation` | `sincpro_framework.entrypoints` |
| **resolved** | An operation with its final binding (precedence applied) and its group | DTO `Resolved` | `sincpro_framework.entrypoints` |
| **surface** | The list of resolved operations: what the gateway actually publishes. Validated, or `ProgrammingError` | `gateway.surface()` | — |
| **manifest** | The surface as frozen, JSON-safe rows, for a snapshot test | `gateway.manifest()` → `ManifestEntry` | — |
| **port** (`Wire`) | The interface a project implements for a transport of its own | abstract class | `sincpro_framework.entrypoints` |
| `bus_call(billing)` | FastAPI dependency: run a DTO on the bus from a hand-written route, the generated routes' way | function | `sincpro_framework.entrypoints.adapters.rest` |
| `failure_kind` | The class attribute that classifies an error for every wire | attribute + `FailureKind` enum | `from sincpro_framework.exceptions import FailureKind` |

"Exposure" is what a use case declares, and the mode enum (`Exposure`). When this skill says *mode*, it
means the enum.

## Architecture

**Inside the framework.** `entrypoints/entrypoint/decorators.py` holds the decorators and
`entrypoints/domain/bindings.py` what they declare, importing only the application layer.
`entrypoints/entrypoint/gateway.py` is the one base every wire extends.
It reads catalogs, applies precedence, validates (fails closed) and hands the surface to the
wire's port. Each wire (`entrypoints/adapters/{rest,rpc,grpc,mcp,queue}/`) is an optional extra
that translates the surface into its library's objects. The core never imports a web library.
The queue wire runs on any `Broker`: a FastStream one (`[faststream]`) or `SqsBroker` (`[aws]`);
`sincpro_framework.entrypoints.sqs_handler([billing])` is a Lambda fed by SQS on
the same wire (`docs/application_components/aws.md`).

**Inside a service:**

```text
my_service/
  domains/<ctx>/
    infrastructure/framework.py   billing = BoundedContext("<ctx>")   + auth.on(billing), interceptors
    services/<use_case>.py        @billing.feature(Command…) + @rest.post(...) / @mcp() ← bindings here
    domain/exceptions.py          class …(DomainError): failure_kind = …
  entrypoints/
    http/app.py                   RestGateway({...}).app()   ← gateway, built last
    http/routes.py                only hand-written routes that call bus_call (bytes, other bodies)
    mcp/server.py                 McpGateway({...}).server()
```

**One call:**

```text
request ─▶ wire (FastAPI route) ─▶ validates DTO once ─▶ billing(dto) ─▶ auth guard, interceptors,
         idempotency, span ─▶ Feature/ApplicationService.execute ─▶ answer
                                         └─ error ─▶ failure_kind ─▶ problem+json / RPC code / gRPC status
```

**Bootstrap order:** bus created → services imported (decorators register) → `auth.on(billing)`,
interceptors, handlers → gateway created (this builds the bus; nothing more can be registered).

## The one rule

**The domain does not know the wire.** No `expose_mcp=True`, no transport types in `services/`. A
gateway reads the bus and marshals DTOs; `gateway(...)` calls the bus, never `execute`.

The exposure decorators (`@rest`, `@rpc`, `@grpc`, `@mcp`, `@queue`) are **not** transport types:
they import no web library and they go **on the existing Feature/ApplicationService in
`services/`**. That is how the domain says "publish this" without knowing HTTP.

## Quick start: the buses exist, add REST routes

Two edits, nothing else:

```python
# 1. domains/billing/services/issue_invoice.py — on the handler that already exists
from sincpro_framework.entrypoints import rest

@billing.feature(CommandIssueInvoice)
@rest.post("/invoices", status=201)
class IssueInvoice(Feature): ...

@billing.feature(QueryInvoice)         # QueryInvoice subclasses sincpro_framework.ddd.Query, a
@rest.get("/invoices/{invoice_id}")      # ReadOnly: a GET on a DTO that does not say it only reads
                                         # is refused — a read with no criteria subclasses
                                         # sincpro_framework.ReadOnly; {invoice_id} is its field
class GetInvoice(Feature): ...

# 2. entrypoints/http/app.py — the only new file
from sincpro_framework.entrypoints import RestGateway

api = RestGateway({"billing": billing}, title="Billing API")
api.group(billing, version="v1")         # /v1/billing/invoices
api.readiness.add("valkey", valkey.ping)  # readiness: a binary, a key, a store — bounded in time
app = api.app()                          # routes, OpenAPI (each entity's contract, ETag), RFC 9457 problems, /healthz, /readyz
```

A component answers many DTOs: serve it as a resource, never with `@rest()` (each DTO would get a
derived `/<dto-name>`):

```python
@sales.feature([CommandPostOrderMessage, QueryOrderTimeline, ...])
@rest.resource("/orders")                 # GET/POST /orders/{id}/messages, PATCH …/{message_id}, …
class OrderTalk(EntityConversation[Order]): ...

@sales.interaction
@rest.resource("/dues")                   # POST /dues, GET /dues/{id}, POST /dues/{id}/answer, …
class DuesAssistant(Interaction[DuesState]):
    @sales.interaction.operation          # only marked methods are operations
    def answer(self, dto: AnswerDues) -> None: ...
```

Ask the service what it serves instead of reading the derivation:
`python -m sincpro_framework.entrypoints routes my_service.entrypoints.http.app:api` — method,
path, DTO, handler, access and role per line. A `ReadOnly` (a `Query` is one) is a `GET` with its
fields in the query string; ids are path `{fields}` of the DTO; an action whose fields are all in
its path is sent with no body.

`uvicorn my_service.entrypoints.http.app:app --timeout-keep-alive 75`: longer than the gateway in
front keeps a connection, or a `POST` is lost now and then. Who may call each route is the bus's
`AccessControl` (see `sincpro-framework-auth`) — open unless a use case restricts it.
FastAPI is underneath `RestGateway`: the project
gets its `APIRouter`s and its application. `prefix="/api"` goes before every path a client calls;
`run()` is only to try it.

## Mistakes an agent makes

- **Registering a Feature, an ApplicationService or a bus in `entrypoints/`** to get a route
  (`@billing.feature(BodyDto)` wrapping the real Command, `BoundedContext(...)` for HTTP). That creates
  a second surface that MCP, RPC and the tests do not see, and it only exists if the router
  module happened to be imported. Instead, decorate the existing handler, or write a
  hand-written route with `bus_call`.
- **Putting the decorators in `entrypoints/`** because "the domain must not know the wire". The
  decorators are not transport. They go on the handler in `services/`.
- **Writing `@app.exception_handler(...)`.** The answer then contradicts the OpenAPI document and
  the other wires. Instead, use `DomainError` + `failure_kind` (below).
- **A plain `Exception` for a refusal the caller should read.** It gets the status but no
  message. Subclass `DomainError`.
- **`group(billing, prefix="")` to drop the alias, without knowing it.** `prefix=None` (the default)
  gives `/{alias}`, `prefix=""` gives no segment, and `version` comes before both:
  `/{version}{prefix}{path}`.
- **Sending the model with every answer, or writing a schema for the client by hand.** The
  discovery document already carries each exposed entity's contract (JSON Schema with
  `x-sincpro`; MCP: the resource `metamodel://<bounded_context>`), and a read answers only
  `model_version`. A client reads the document once (`metaFromContract` in `@sincpro/criteria`,
  `restTransport` in the web framework) — docs/core/domain.md. In a document of several contexts
  a class is found by following the `$ref` of its operation, whose entities are named in
  `x-sincpro-entities` (OpenAPI) or its tags (OpenRPC), never by guessing `Session`: the second
  context with a class of that name publishes `courses.Session`.
- **Calling a sincpro API from Python with hand-written `httpx` calls and copied DTOs.** Generate the
  client: `python -m sincpro_framework.entrypoints export-client-contract app.http:gateways contracts`,
  then `python -m sincpro_framework.entrypoints.service_client contracts/billing.contract.json --out clients`
  (`--check` in CI). `BillingClient(url).open_account(CommandOpenAccount(…), {"x-correlation-id": …})`
  answers the typed DTO; a refusal is `OperationFailed.problem` (`docs/entrypoints/python-client.md`).
- **Creating the gateway before `auth.on(billing)` / interceptors.** The gateway reads the bus's
  access when it is built, and a wiring error of what comes later waits for the next execution.
- **Turning off `health_path` / `metrics_path` and rewriting `/health` or a readiness route.**
  `app()` gives `/healthz` (liveness), `/readyz` (readiness) and `/metrics` when Prometheus
  records. A check of your own (a binary, a model, a store) is `gateway.readiness.add(name,
  check, timeout=)` — a 503 naming it when it fails, and gRPC's health follows it
  (`docs/entrypoints/readiness.md`).
- **Calling `execute` from a route.** That skips auth, idempotency, the span and Sentry. Call the
  bus (`bus_call`, or `billing(dto)` in-process).
- **Sending a `DELETE`'s fields in its body, or a `POST`'s in its query string.** A field travels
  where its method reads it — the URL on `GET`/`DELETE`, the body otherwise; elsewhere it is a
  `422` naming it (`DELETE /issues/{id}?dry_run=true`, never `{"dry_run": true}` as a body).

## When the route cannot be generated: a hand-written route + `bus_call`

What a wire can carry is the wire's (`Wire.carries_bytes`). The built-in gateways carry JSON
today, the gRPC gateway included (`Struct`, unary), so a Command with a `bytes` field (a file, an
image) gets no generated route. A `@rest.post` (or `@mcp()`, `@rpc()`, `@grpc()`…) on its handler
is **refused** on such a wire: `verify()` names it and the build raises `ProgrammingError`. Remove
that binding; don't wrap the Command in a new Feature. (Python service to Python service,
`remote_execution` carries `bytes` as they are, over a gRPC stream — no route needed.) The same applies when the client's body is not the Command (base64 instead of bytes,
renamed fields). The Command and its Feature stay
as they are. The route goes in `entrypoints/`, translates the body into the Command and calls the
bus through `bus_call`, which runs the same path as a generated route (auth, idempotency, span,
Sentry):

```python
from fastapi import APIRouter, Depends
from sincpro_framework.entrypoints.adapters.rest import BusCall, bus_call, problem_responses

uploads = APIRouter(prefix="/v1/documents", tags=["documents"])

@uploads.post("/measure", operation_id="CommandMeasureDocument",
              responses=problem_responses(documents, CommandMeasureDocument))
async def measure(body: DocumentBody, call: BusCall = Depends(bus_call(documents))) -> Measured:
    return await call(CommandMeasureDocument(content=body.content()))   # translate, then call

app = api.app()
app.include_router(uploads)
assert api.verify(app) == []             # also catches a hand-written route colliding with a generated one
```

The route translates and calls; it orchestrates nothing. Two use cases chained together are an
ApplicationService in `services/`. Runnable version, in the framework repo: `docs/entrypoints/rest.md`, "A DTO that
cannot travel as JSON".

A file the client uploads needs no route of yours: publish an id to write with what it may be
(`storage.publish(key, Access.WRITE, ..., types=[FileType.PDF], max_bytes=...)`), the client
`PUT`s the bytes to `/files/uploads/{id}` (`RestGateway.app(files=storage)`) — or to the bucket's
presigned URL (`storage.direct(key, Access.WRITE)`), and the claiming use case then asks
`storage.validate(key, types, max_bytes)` — and the Command carries the key or the id. Never base64
in JSON. A file anybody may read (a logo, a public picture) lives under the storage's
`public_prefix`: its `url` is stable — the CDN's (`public_base_url`) or `/media/{key}`
(`docs/application_components/object-storage.md`, "Public files" and "What an upload may be").

A file that should not sit in memory goes through `ObjectStorage` (`docs/application_components/object-storage.md`,
"Whole, or by parts" and "The entrypoint's side"): the route puts the upload's file
(`storage.put(key, upload.file, ...)`, read to its end by the store), the Command carries the key or
the publication id, and the Feature reads `storage.get(key)` when it needs the bytes whole or
`storage.stream(key)` by parts. A download answers `storage.direct(key)` as a redirect when the
storage serves the bytes itself, else `StreamingResponse(storage.stream(key).chunks())`. A tool
or route handed a URL instead of the bytes calls `storage.fetch(url, key, max_bytes=...)`: the bytes
stream into the store, refused past the size or the time, nothing kept when refused.

**Security to weigh — warn the user, never decide for them.** The framework imposes no restriction
here ("security is the client's"); when a task does one of these, say what it exposes and which
option closes it, and let the user choose:

- **`storage.fetch` of a URL a user gave** reads whatever it points at: any scheme the standard
  library opens — `file:///etc/passwd` reads the server's own files — and any host, a private
  address or the cloud's metadata endpoint (`169.254.169.254`) included (SSRF). What closes it:
  `schemes={"https"}`, `allowed_hosts={...}`, `max_bytes=`, a short `timeout=`; a host rule judges
  the name, not where DNS points it.
- **`storage.direct` / `presign` URLs** open as often as they are used while they live — the
  publication's `max_uses` counts the id, not the URL. Keep them short (a minute by default).
- **An upload route** takes what it is sent: no size cap unless the route sets one, a
  `Content-Type` and a filename the client claims. Put a limit in the route; never build a key or
  a path from the filename unchecked (`LocalObjectStore` refuses `../`, other systems may not).
- **`ObjectStorage(store)` without a secret** hands out unsigned publication ids: anyone who
  guesses one has nothing to forge. Pass the service's secret.
- **`/readyz` answers which dependency failed and why**: on a public host that names the
  service's internals. Serve probes on an internal port or path when that matters.

## Errors: declare them, don't handle them

A project's exception subclasses `DomainError` and declares `failure_kind`. Every wire maps it to
its own code (REST status, JSON-RPC code, gRPC status):

```python
from sincpro_framework.ddd import DomainError
from sincpro_framework.exceptions import FailureKind

class ExtractionError(DomainError):
    failure_kind = FailureKind.INVALID       # REST 422, message in `detail`

class EngineUnavailable(DomainError):
    failure_kind = FailureKind.UNAVAILABLE   # REST 503
```

Only a `DomainError`'s message reaches the caller. A plain `Exception` with `failure_kind` gets
the status but no `detail`; one without it is a 500 that says nothing.

Every wire draws the same `Problem` (`from sincpro_framework import problem_of, Problem, NextStep`):
`kind`, `reason`, `status`, `detail`, `next_step`, `guidance`, `retryable`, `retry_after`,
`errors`, `trace_id` (the failure's log line and span carry it), `extensions` — RFC 9457 on REST, `data` on JSON-RPC, `ErrorInfo`/`RetryInfo` on gRPC,
a tool error with structured content on MCP. An error changes it by declaring `next_step` /
`guidance`, or anything else with `refine_problem(self, problem) -> Problem`. A route of the
project's own answers `problem_of(error)` (`.status`, `.model_dump(mode="json")`) — never a
mapping table of its own. Docs: `docs/core/failures.md` "One problem, on every wire".

## Every wire, one base

```python
from sincpro_framework.entrypoints import RestGateway, GrpcGateway, McpGateway, RpcGateway

RestGateway({"billing": billing}).app()
RpcGateway({"billing": billing}).run()
GrpcGateway([billing]).run("0.0.0.0:50051")
McpGateway([billing, sales]).server().run()
```

One gateway can carry N buses: `RestGateway({"billing": billing, "sales": sales})`. Name the
alias (`{"billing": billing}`) on a public wire, so renaming the bus never moves a URL or a tool.

## Two ways to say what is published

- **`DECLARED`** (the default of every gateway that names its wire): only what a use case binds
  to that wire. Nothing is public by forgetting.
- **`CATALOG`**: every use case of every bus, each one logged, narrowed with `add(bus,
  include=, exclude=)`, `layers=` or `@internal`. In `DECLARED`, `include` only narrows. It
  never publishes.

`RestGateway` also takes `profile` (`Profile`, from `sincpro_framework.entrypoints`):
`Profile.RESOURCE` (the default, `DECLARED`, REST paths) or `Profile.RPC` (implies `CATALOG`, `POST /{alias}/{kebab(Dto)}`, RPC over HTTP). An explicit
`exposure=` wins over what the profile implies.

Composition on the gateway, for a binding the code does not declare: `gateway.bind(Command,
RestBinding(...))` **publishes**; `gateway.override(Command, status=202)` only **reshapes** a
binding that exists (alone, it is refused).

What `group(...)` sets, by wire: REST uses `prefix`, `version`, `tags`. JSON-RPC uses
`namespace`, `version`. gRPC uses `package`, `version`. MCP uses `prefix` (tool-name prefix).
Queue uses `prefix` (channel), `namespace` (consumer group). A field another wire reads is
ignored by this one.

The decorators import no transport library, so `services/` stays clean:

```python
from sincpro_framework.entrypoints import grpc, mcp, queue, rest, rpc

@billing.feature(CommandIssueInvoice)
@auth.requires(BillingPermission.ISSUE)
@billing.idempotency(expires_after=timedelta(hours=24))
@rest.post("/invoices", status=201, location="/invoices/{number}")
@rpc()
@grpc()
@mcp(title="Emitir factura", destructive=False)
class IssueInvoice(Feature): ...

@billing.feature(QueryInvoice)
@auth.requires(BillingPermission.READ)
@rest.get("/invoices/{invoice_id}")
@mcp()                                   # read-only: it is a Query
class GetInvoice(Feature): ...
```

One binding per wire per class; a second is refused. `@internal` stays absolute. A `replaces=`
handler inherits, wire by wire, the binding of the one it replaces.

## The rules that matter

- **Gateways are made last.** Adding a bus to a gateway builds it, and a wiring error surfaces
  there — register `auth.on(billing)`, interceptors and handlers first. What is registered later answers
  from the next execution.
- **The build fails on what cannot be served, never on access.** Access is open unless a use case
  declares `@auth.authenticated` / `@auth.requires`; the gateway logs each use case it publishes
  open. A `{field}` in a path must be a Command field. Wrong hints, reserved names, `@internal` + a binding,
  a deprecation past its sunset — all refused, every reason at once, `ProgrammingError`.
- **The facade is handed back, not started.** `.routes()`, `.app()`, `.server()`, `.handlers()` let
  the project add middleware, interceptors, plugins. `.run(...)` is the one-liner.
- **Real time starts in the application; the wire only carries it.** A write tells
  `use_context().notices().notify(topic, position)` once stored (`ChangeNotice`, no data); the
  read answers its `topic` (and the `position` it read at). `RestGateway.app()`
  serves `GET /changes?topic=…&topic=…`: each topic opened by the read whose DTO
  says `notice_topic(bounded_context, key)`, called as the caller (a refusal is its status, a
  read answering another topic a 404), then one SSE `notice` per change for `changes_lasting`
  (five minutes; the reconnect authorizes again), any number of topics on one stream unless
  `changes_topics_max` says how many. Interactions' `read`, conversations'
  `Timeline` and `Inbox` tell out of the box. The client stays REST + snapshot: on a notice whose
  position is not the one it holds, it reads again. Never put a polling loop or a data stream in
  an entrypoint. Docs: `docs/entrypoints/changes.md`.
- **Snapshot the surface in CI.** `gateway.manifest()` is frozen, JSON-safe and sorted; assert it
  against a snapshot so the public API only moves on purpose.
- **One failure classification, each wire's code.** `common.failures.refined_failure_kind(error)`
  decides the kind — the one the error's class declares (`failure_kind = …`), else `invalid` /
  `unauthenticated` / `permission_denied` / `conflict` / `domain` / `internal`; every wire maps it
  (REST status, JSON-RPC code, gRPC status). A project's own `Wire` calls the same function. A `DomainError`'s message reaches the caller;
  an internal failure says nothing.

## References

- [references/gateway.md](references/gateway.md) — the shared gateway: catalog, declared exposure, groups, precedence, manifest, the `Wire` port
- [references/wires.md](references/wires.md) — REST, JSON-RPC, gRPC, MCP mapping and naming
- [references/queue.md](references/queue.md) — `QueueGateway`: consuming Commands/events from a broker
- [references/remote-execution.md](references/remote-execution.md) — a bounded context hosted by another service (`serve`, context map, `hosted_by` in code — and which wins)

## Related

- A program on the customer's machine: `sincpro-framework-desktop`
- Caching and idempotency around a use case: `sincpro-framework-caching`
- Auth declarations and providers: `sincpro-framework-auth`
- The bus itself: `sincpro-framework`
