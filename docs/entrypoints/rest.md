# Publish REST operations

`RestGateway` publishes the use cases of one or more bounded contexts as HTTP routes: a router per
context, one OpenAPI document, and every failure as problem details. A use case says its route next to
its code. The gateway checks the whole surface and answers an application of
[FastAPI](https://fastapi.tiangolo.com/), which the project serves and extends as any other. For a file
you can run first, start with
[one catalog operation](first-service.md).

## The problem: a route written by hand for each use case

Billing has forty use cases and a module with forty route functions. Each one parses the same fields
again, finds out who is calling in its own way, calls the handler and turns whatever it raises into an
answer. A few months later one route answers 500 for an invoice that does not exist, another one
forgot the permission, the document says 422 where the code answers 409, and `GET /invoices/names`
never answers because `GET /invoices/{id}` was added before it. The use cases are right. What drifted
is the code around them.

## The engineering concept

- A route is a [Remote Facade](https://martinfowler.com/eaaCatalog/remoteFacade.html) (Fowler): a thin
  layer that translates and adds no rule of the business.
- The meaning of a method and of a status is fixed by
  [HTTP Semantics, RFC 9110](https://www.rfc-editor.org/rfc/rfc9110): a `GET` changes nothing, a 201
  says where what it created is, a 204 has no body.
- What a service publishes is described by [OpenAPI 3.1](https://spec.openapis.org/oas/v3.1.0), and a
  failure is answered as [Problem Details, RFC 9457](https://www.rfc-editor.org/rfc/rfc9457).

## How the industry solves it, and the alternatives

| Approach | What it gives | What it costs |
|---|---|---|
| A function per route (FastAPI, Flask) | Full control of each request | The identity, the threads and the failures are written again in each one |
| A controller per module (NestJS, Spring MVC) | Typed routes, grouped | A second layer to write before a use case is published |
| Routes generated from a table (Django REST Framework, admin tools) | List, read, create and update for free | The API is the table: an action with a rule of its own has no place |
| A gateway product (Kong, API Gateway) | Limits, TLS and routing before the service | It knows neither the use case nor its DTO |

## How Sincpro does it, and why

- **The use case says its route.** `@rest.post("/invoices", status=201)` is one line on the Feature,
  which receives its DTO and never a request. `@rest` knows no web library.
- **FastAPI is underneath, and at hand.** It validates, serves and documents. The project gets the
  application and its routers, so a route by hand, a middleware or a `lifespan` are the ones of FastAPI.
- **Nothing is public by forgetting.** `Profile.RESOURCE`, the default, publishes only what declares a
  route. `Profile.RPC` publishes every use case as a procedure at `POST /{alias}/{name-of-the-dto}`,
  and logs each one: for an internal service whose clients call operations and not resources.
- **The surface is checked before it is served.** Two operations on one path, a path that names a field
  the DTO does not have, a `GET` that writes, a 204 with an answer: the application is not built, and
  every reason is told at once.
- **The DTO is validated once.** The fields in the path join the body before it is validated, and the
  path wins. A field sent where the route does not read it is refused, never dropped: a `dry_run` lost
  on the way would run the real write.
- **A route of the project's runs the same path.** `bus_call(billing)` is what a generated route uses, so
  one written by hand skips neither the permissions, nor the idempotency, nor the trace. The use case
  runs on [the threads of its bus](../core/async.md), so an `execute` that waits never stops the server.
- **A fixed path answers before one with a field.** `/invoices/names` is added before `/invoices/{id}`,
  whatever the order they were registered in.
- **The document says what the route does.** Who may call it, the failures it can answer, the
  `Idempotency-Key` it needs and the entity it belongs to are read from the same declarations the bus
  obeys.

```mermaid
sequenceDiagram
    participant Client
    participant Route as Route (generated or yours)
    participant Bus as bus, on its own thread
    participant Feature
    Client->>Route: POST /v1/billing/invoices/F-10/cancel {"why": "duplicate"}
    Route->>Route: path and body joined, the DTO validated once
    Route->>Bus: call(dto) with the credentials and the context of the request
    Bus->>Bus: who is calling, may they, has it run already
    Bus->>Feature: execute(dto)
    alt answered
        Feature-->>Client: the declared status and its answer
    else refused
        Feature-->>Client: application/problem+json with its status
    end
```

## Executable example

### Declare the routes on the use cases

```python
from fastapi import APIRouter, Depends, FastAPI
from fastapi.testclient import TestClient

from sincpro_framework import DataTransferObject, Feature, ReadOnly, BoundedContext, exceptions
from sincpro_framework.ddd.exceptions import DomainError
from sincpro_framework.entrypoints import RestGateway, rest
from sincpro_framework.entrypoints.adapters.rest import (
    BusCall,
    bus_call,
    install_problem_handlers,
    operation_extra,
    problem_responses,
)
from sincpro_framework.plugins.auth import AccessControl, Identity, Permission
from sincpro_framework.plugins.auth.server.adapters.static_tokens import StaticProvider


class BillingPermission(Permission):
    ISSUE = "billing.invoice.issue"


class CommandIssueInvoice(DataTransferObject):
    total: int


class Issued(DataTransferObject):
    number: str


class QueryInvoice(ReadOnly):                         # it only reads: a GET may answer it
    invoice_id: str


class Invoice(DataTransferObject):
    invoice_id: str
    status: str = "issued"


class CommandCancelInvoice(DataTransferObject):
    invoice_id: str
    why: str


class CommandRemoveInvoice(DataTransferObject):
    invoice_id: str


class InvoiceNotFound(DomainError):
    failure_kind = exceptions.FailureKind.NOT_FOUND


token = {"authorization": "Bearer t-1"}
auth = AccessControl[BillingPermission](
    providers=[
        StaticProvider(
            {"t-1": Identity.user("user:1", permissions={BillingPermission.ISSUE})}
        )
    ]
)
billing = BoundedContext("billing", log_after_execution=False)


@billing.feature(CommandIssueInvoice)
@auth.requires(BillingPermission.ISSUE)
@rest.post("/invoices", status=201, location="/invoices/{number}")
class IssueInvoice(Feature):
    """Issue an invoice."""

    def execute(self, dto: CommandIssueInvoice) -> Issued:
        return Issued(number=f"F-{dto.total}")


@billing.feature(QueryInvoice)
@rest.get("/invoices/{invoice_id}", responses=(InvoiceNotFound,))     # no permission: open to anyone
class GetInvoice(Feature):
    def execute(self, dto: QueryInvoice) -> Invoice:
        if dto.invoice_id == "F-404":
            raise InvoiceNotFound(f"invoice {dto.invoice_id} does not exist")
        return Invoice(invoice_id=dto.invoice_id)


@billing.feature(CommandCancelInvoice)
@auth.requires(BillingPermission.ISSUE)
@rest.post("/invoices/{invoice_id}/cancel")
class CancelInvoice(Feature):
    def execute(self, dto: CommandCancelInvoice) -> Invoice:
        return Invoice(invoice_id=dto.invoice_id, status=f"cancelled: {dto.why}")


@billing.feature(CommandRemoveInvoice)
@auth.requires(BillingPermission.ISSUE)
@rest.delete("/invoices/{invoice_id}")
class RemoveInvoice(Feature):
    def execute(self, dto: CommandRemoveInvoice) -> None:
        return None


auth.on(billing)
```

### Serve them

A group gives a context its prefix, its version and its tags. Without one, the prefix is the name of the
bus. `RestGateway(…, prefix="/api")` goes before all of them.

```python
api = RestGateway([billing], title="Billing API")
api.group(billing, version="v1")                      # /v1/billing/…
client = TestClient(api.app())

created = client.post("/v1/billing/invoices", json={"total": 10}, headers=token)
assert created.status_code == 201
assert created.headers["location"] == "/v1/billing/invoices/F-10"

read = client.get("/v1/billing/invoices/F-10")
assert read.json() == {"invoice_id": "F-10", "status": "issued"}

cancelled = client.post(
    "/v1/billing/invoices/F-10/cancel", json={"why": "duplicate"}, headers=token
)
assert cancelled.json()["status"] == "cancelled: duplicate"

removed = client.delete("/v1/billing/invoices/F-10", headers=token)
assert (removed.status_code, removed.content) == (204, b"")
```

### What a caller reads when it fails

A client switches on `kind`, `reason` and `next_step`, never on the words. `guidance` is for a person or
an agent, in the first language of `Accept-Language`.

```python
missing = client.get("/v1/billing/invoices/F-404")
assert missing.status_code == 404
assert missing.headers["content-type"] == "application/problem+json"
problem = missing.json()
assert (problem["kind"], problem["reason"]) == ("not_found", "INVOICE_NOT_FOUND")
assert problem["next_step"] == "do_not_retry"

refused = client.post("/v1/billing/invoices", json={"total": 1})
assert refused.status_code == 401 and "www-authenticate" in refused.headers

invalid = client.post("/v1/billing/invoices", json={"total": "ten"}, headers=token)
assert (invalid.status_code, invalid.json()["errors"][0]["pointer"]) == (422, "#/total")

lost = client.post("/v1/billing/invoices?total=3", json={"total": 1}, headers=token)
assert lost.json()["errors"][0]["detail"] == "POST reads total from the body: send it there"
```

### A route of your own beside the generated ones

`router` gives the routes to an application the project already has. The one it answers by hand is left
out, and `verify(app)` checks both together.

```python
app = FastAPI(separate_input_output_schemas=False)
install_problem_handlers(app)
app.include_router(api.router(billing, exclude=[CommandIssueInvoice]))
mine = APIRouter(prefix="/v1/billing")


@mine.post(
    "/invoices",
    status_code=201,
    operation_id="CommandIssueInvoice",
    responses=problem_responses(billing, CommandIssueInvoice),
    openapi_extra=operation_extra(billing, CommandIssueInvoice),
)
async def issue(cmd: CommandIssueInvoice, call: BusCall = Depends(bus_call(billing))) -> Issued:
    return await call(cmd)


app.include_router(mine)
assert api.verify(app) == []

by_hand = TestClient(app)
answered = by_hand.post("/v1/billing/invoices", json={"total": 3}, headers=token)
assert answered.json() == {"number": "F-3"}
assert by_hand.post("/v1/billing/invoices", json={"total": 3}).status_code == 401

document = app.openapi()
described = document["paths"]["/v1/billing/invoices"]["post"]
assert described["x-sincpro-requires"] == ["billing.invoice.issue"]
assert document["components"]["securitySchemes"] == {
    "static": {"type": "http", "scheme": "bearer"}
}
```

### A body that is not the DTO

A client that can only send base64 is a matter of HTTP. The route decodes it, and the use case keeps a
DTO that says what it needs.

```python
import base64
import binascii


class CommandMeasureDocument(DataTransferObject):
    content: bytes


class Measured(DataTransferObject):
    size_bytes: int


class DocumentUnreadable(DomainError):
    failure_kind = exceptions.FailureKind.INVALID


documents = BoundedContext("documents", log_after_execution=False)


@documents.feature(CommandMeasureDocument)
class MeasureDocument(Feature):
    def execute(self, dto: CommandMeasureDocument) -> Measured:
        return Measured(size_bytes=len(dto.content))


class DocumentBody(DataTransferObject):
    content_base64: str


uploads = APIRouter(prefix="/documents", tags=["documents"])


@uploads.post(
    "/measure",
    operation_id="CommandMeasureDocument",
    responses=problem_responses(documents, CommandMeasureDocument),
)
async def measure(body: DocumentBody, call: BusCall = Depends(bus_call(documents))) -> Measured:
    try:
        content = base64.b64decode(body.content_base64, validate=True)
    except binascii.Error as error:
        raise DocumentUnreadable("content_base64 is not valid base64") from error
    return await call(CommandMeasureDocument(content=content))


documents_api = RestGateway([documents])
documents_app = documents_api.app()
documents_app.include_router(uploads)
assert documents_api.verify(documents_app) == []

uploading = TestClient(documents_app)
encoded = base64.b64encode(b"%PDF-1.7").decode()
sent = uploading.post("/documents/measure", json={"content_base64": encoded})
assert sent.json() == {"size_bytes": 8}
unreadable = uploading.post("/documents/measure", json={"content_base64": "@@"})
assert (unreadable.status_code, unreadable.json()["reason"]) == (422, "DOCUMENT_UNREADABLE")
```

### Read page after page

A `Query` carries its criteria, sent as JSON in the query string. The caller repeats the same question
with the cursor it was given.

```python
import json

from sincpro_framework.ddd import Criteria, Query, ResponsePaginatedQuery


class QueryMovements(Query):
    account: str


class ResponseMovements(ResponsePaginatedQuery):
    movements: list[int]


ledger = BoundedContext("ledger", log_after_execution=False)


@ledger.feature(QueryMovements)
@rest.get("/movements")
class ListMovements(Feature):
    def execute(self, dto: QueryMovements) -> ResponseMovements:
        start = int(dto.criteria.cursor or 0)
        end = start + dto.criteria.limit
        return ResponseMovements(
            movements=list(range(start, min(end, 7))), cursor=str(end) if end < 7 else None
        )


reader = TestClient(RestGateway([ledger]).app())
asked = {"account": "1101", "criteria": json.dumps({"pagination": {"limit": 3}})}
movements, cursor = [], None
while True:
    page = reader.get(
        "/ledger/movements", params=asked | ({"cursor": cursor} if cursor else {})
    ).json()
    movements += page["movements"]
    cursor = page["cursor"]
    if cursor is None:
        break
assert movements == [0, 1, 2, 3, 4, 5, 6]

query = QueryMovements(account="1101", criteria=Criteria.model_validate({"pagination": {"limit": 3}}))
pages = query.pages(ledger, ResponseMovements)                    # the same, inside the process
assert [page.movements for page in pages] == [[0, 1, 2], [3, 4, 5], [6]]
```

### Every use case, as a procedure

```python
from sincpro_framework.entrypoints import Profile


class CommandCloseMonth(DataTransferObject):
    month: str


closing = BoundedContext("closing", log_after_execution=False)


@closing.feature(CommandCloseMonth)
class CloseMonth(Feature):                            # it declares no route
    def execute(self, dto: CommandCloseMonth) -> None:
        return None


assert RestGateway([closing]).addresses() == {}                # and none is published for it
procedures = RestGateway([closing], profile=Profile.RPC)
assert procedures.addresses() == {
    "closing.CommandCloseMonth": {
        "method": "POST", "path": "/closing/command-close-month", "path_fields": []
    }
}
```

### A surface that does not hold is not served

```python
clashing = RestGateway([billing]).route(CommandCancelInvoice, "POST /invoices")
[clash] = clashing.verify()
assert clash.startswith("rest: POST /billing/invoices answers both")
try:
    clashing.app()
except exceptions.ProgrammingError as told:
    assert "refuses its surface" in str(told)
else:
    raise AssertionError("a surface that does not hold was served")
```

## Reference

### What a use case declares

| Written on the handler, or on its DTO | Effect |
|---|---|
| `@rest.get(path)`, `post`, `put`, `patch`, `delete` | The method and the path, under the prefix of its context. A `{name}` in the path is a field of the DTO |
| `@rest()` | Both derived: `GET` for a `ReadOnly` and `POST` for the rest, at the name of the DTO without `Command` or `Query` |
| `@rest.resource(base)` | Every operation of a component under one base: [REST resources](resources.md) |
| `status=` | The status of an answer: 200, or 204 when it answers nothing |
| `location=` | The `Location` of a 201, filled from the answer |
| `tags=`, `summary=` | Its place in the document. Tags add to the ones of the group |
| `responses=` | The errors to document, each with the status of its kind |
| `deprecated=` | `True`, or `Deprecation(since=, sunset=, replacement=)`. A sunset already past is refused |
| `@internal` | On no wire, whatever a gateway includes |

### The gateway

| `RestGateway(…)` | |
|---|---|
| `RestGateway([billing, …], title=, version=, layers=, profile=Profile.RESOURCE, exposure=None, prefix="", port=None)` | The surface of one or more buses. `port` takes a `RestWire` of the project's, to derive, name or order its routes another way |
| `.add(billing, include=, exclude=)`, `.add("alias", billing)` | One more context, narrowed |
| `.group(billing, prefix=, version=, tags=)` | Its conventions: `{prefix of the gateway}/{version}{prefix}` |
| `.route(Command, "GET /invoices/{id}/summary")` | A route written where the application is composed. It wins over the decorator |
| `.override(Command, status=201)`, `.bind(Command, RestBinding(…))` | Change some fields of a route; publish a use case that declares none |
| `.app(…)` | The whole application |
| `.run(host="127.0.0.1", port=8080)` | Serves it with uvicorn, to try it |
| `.router(billing, exclude=[…])`, `.routers()` | Its routes, for an application of the project's |
| `.verify()`, `.verify(app)` | Why it would be refused; with an application, what its routes break together |
| `.find_problems()` | What is served and a reader would not find |
| `.manifest()`, `.surface()`, `.addresses()` | What it publishes, as data: for a snapshot in a test |
| `.readiness` | What the service needs before it takes traffic: [readiness](readiness.md) |

`python -m sincpro_framework.entrypoints routes app.http:api` prints every route with its DTO, its
handler, who may call it and what it is for its entity.

### What `app()` serves besides the operations

| Path | Option | What it is |
|---|---|---|
| `/openapi.json`, `/docs`, `/redoc` | those of `FastAPI(…)` | The document, with an `ETag`: a client that has it is answered 304 |
| `/healthz`, `/readyz` | `health_path`, `ready_path` | [Liveness and readiness](readiness.md) |
| `/metrics` | `metrics_path` | The scrape, when the process records to [Prometheus](../application_components/metrics.md) |
| `/client-contract/{alias}.json` | `contract_path` | The [contract](contracts.md) a client is generated from |
| `/changes` | `changes_path`, `changes_lasting`, `changes_topics_max` | [Live changes](changes.md), when a read answers a topic |
| `/files/{token}`, `/media/{key}` | `files`, `files_path`, `public_path` | The [stored files](../application_components/object-storage.md), given a storage |

A path of `None` serves nothing there. The prefix of the gateway goes before the contract, the changes
and the files, which a client calls, and not before the probes, the metrics and the document. Any other
option goes to `FastAPI(…)`.

### What a route reads

| From | What |
|---|---|
| The path | Fields of the DTO. They win over the body |
| The body of `POST`, `PUT`, `PATCH` | The rest of the DTO, as a JSON object |
| The query string of `GET`, `DELETE` | Each field of the DTO. One that is not plain, as JSON |
| `Authorization`, cookies, `X-Api-Key` | The credentials the providers of the bus read: [identity](../application_components/identity/README.md) |
| `Idempotency-Key` | Required when the use case runs [once](../application_components/reliability/idempotency.md) and its Command does not identify itself |
| `X-Correlation-Id`, `X-Causation-Id`, `X-Execution-Id`, `traceparent`, `baggage`, `sincpro-context` | The [context](../core/context.md#propagation) of the call |
| `Accept-Language` | The language of the call, when nothing else says it |

### What a route answers

| Status | When |
|---|---|
| The declared one, 200 or 204 | It answered |
| 400 | The body or a value of the query is not JSON, or the `Idempotency-Key` is missing |
| 401, 403 | Who is calling is not known, with `WWW-Authenticate`; or may not do it |
| 404, 405 | No such record, no such route, no such method |
| 409 | The record changed or exists already, or the same request is still running |
| 422 | A field does not validate, or a rule of the business refused it |
| 429, 503 | Try again later, with `Retry-After` |
| 504 | Another service was asked and never answered: it may have run |
| 500 | Anything else. The answer says nothing of the inside, only the trace to look it up by |

The kind of each error and its status are in [failures](../core/failures.md#failure-classification).

### For a route of the project's (`sincpro_framework.entrypoints.adapters.rest`)

| Name | What it does |
|---|---|
| `Depends(bus_call(billing))` | Gives the route `call`: `await call(dto)` runs it as a generated route does |
| `install_problem_handlers(app)` | Every failure of the application as a problem, and its document saying so. `app()` does it already |
| `problem_responses(billing, Command, errors=())` | `responses=` of a route: the failures it can answer |
| `operation_extra(billing, Command)` | `openapi_extra=` of a route: who may call it, and the `Idempotency-Key` it needs |
| `failure_answer(request, error)` | The answer to an error, for a handler of the project's |
| `acting_credentials`, `request_context` | The dependencies `bus_call` uses: who the request says is calling, and what it carries |

### The names in the document

The document writes each definition once, under `components.schemas`: the `Criteria` every list takes,
an entity a hundred routes answer. It grows with the classes a service publishes and not with its
routes. When a class of the service is named like one of criteria's own, `Item` say, the parameters
point at `Item-Parameter`, beside the service's `Item`. Two classes of the service with one name are
both there: the ones a route receives or answers with their module before them, as FastAPI names them,
and an entity whose name another class has with its context before it, `courses.Session`
([one name, one class](contracts.md#how-sincpro-does-it-and-why)).

<a id="diagnose-http"></a>

## Diagnose a request

| Observation | Inspect |
|---|---|
| A route is missing | It declares no `@rest`, or it is `@internal`, or the gateway excludes it: `routes` lists what is served. Run the DTO on the bus to check the use case apart |
| 401 or 403 | What the provider read of the request, and what the operation requires. Being known does not grant a permission |
| Two spans per request, and the query written in one | An instrumentation of FastAPI besides the framework's. Its own is off unless it is asked for (`gateway.app(telemetry={"tracing": True})`); `FastAPIInstrumentor` is not needed |
| 422 on a field that was sent | Where it was sent: the body of a `GET` and the query string of a `POST` are not read |
| 409 | `reason` says which: read the record again, or wait for the request that is still running |
| 502 or 500 once in a while, and the request is in no log of the service | The gateway sent it through a connection the service was closing. Keep them longer than the gateway does: `uvicorn my_service.http:app --timeout-keep-alive 75` |

## What it does not do

- **It decides nothing of how it is deployed.** `app()` answers the application, and
  `uvicorn my_service.http:app` serves it, with its processes and its limits. `run()` is to try it.
  Behind nginx, Kong or a load balancer, which keep a connection for 60 seconds, add
  `--timeout-keep-alive 75`. uvicorn closes one at 5, and the request that arrives in that instant is
  lost: the gateway repeats a `GET`, and never a `POST`.
- **It decides nothing about who may call.** That is the `AccessControl` of each bus. A dependency of
  FastAPI is no permission: the same use case is called by a queue and by another context.
- **It reads JSON.** A form, a file in parts or a websocket is a route of the project's; a large file is
  sent to the [object storage](../application_components/object-storage.md).
- **It limits neither the size of a body nor who a browser may call from.** Those are the proxy's, or a
  middleware added to the application.

[Gateway](../../sincpro_framework/entrypoints/entrypoint/rest.py) ·
[Wire](../../sincpro_framework/entrypoints/adapters/rest/wire.py) ·
[Failures of a request](../../tests/entrypoints/adapters/rest/test_rest_call_path.py) ·
[Tests of the surface](../../tests/entrypoints/adapters/rest/test_rest_gateway.py) ·
[Entrypoints](README.md)
