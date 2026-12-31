# MCP

The MCP gateway publishes declared use cases of one or more buses as tools of a
[Model Context Protocol](https://modelcontextprotocol.io/specification) server. An AI assistant
lists the tools, reads each one's description, input schema and hints, and calls them. Every
call runs the bus, so authorization, idempotency, tenancy and observability apply exactly as
they do for a Python caller. Sincpro's own MCP servers, the ones that connect an assistant to
the ERP, are built on this gateway.

## The problem

An accountant asks the company assistant: "register the 900 BOB that Acme paid on INV-14".
The assistant needs three things from the ERP. A list of operations it may use, each with a
description written for a model. An input schema precise enough to fill without guessing.
And an answer it can reason about when the ERP says no: the invoice only owes 500.

The usual first version is a hand-written FastMCP function per operation. It copies the
DTO's fields into a signature, calls the repository directly and returns a dict. Each copy
drifts from the real operation. The function skips the permission check the REST route has.
A database error reaches the model as a stack trace with a connection string in it. A tool
described as "check a payment" writes one, and the client never asks for confirmation.

The opposite mistake publishes every registered use case. The assistant then sees the ledger
rebuild that operations runs at night, and nothing in the build says it was never meant for it.

## The engineering concept

MCP is an open protocol on top of [JSON-RPC 2.0](https://www.jsonrpc.org/specification). A
server answers `tools/list` with each tool's `name`, `description`, `inputSchema` and
[tool annotations](https://modelcontextprotocol.io/specification/2025-11-25/server/tools):
`readOnlyHint`, `destructiveHint`, `idempotentHint` and `openWorldHint`. A client calls
`tools/call`. A tool that fails answers a result with `isError: true`, not a protocol error,
so the model reads the failure and decides what to do next. Servers also publish resources a
client reads by URI. Over HTTP the server is an OAuth 2.1 resource server and advertises its
authorization server through
[Protected Resource Metadata (RFC 9728)](https://www.rfc-editor.org/rfc/rfc9728).

Architecturally the MCP server is a driving adapter in
[ports and adapters](https://alistair.cockburn.us/hexagonal-architecture/): it turns a
protocol message into a call on the application and the answer back into the protocol. It owns
no business rule.

## How the industry solves it, and the alternatives

| Approach | What it gives | What it costs |
|---|---|---|
| [FastMCP](https://gofastmcp.com) functions written by hand | A tool per decorated function, schema from the signature, fast to start | A second definition of each operation; guards, tenancy and error masking are re-done per function |
| Official MCP SDK, low-level server | Full control of every message | Schemas, validation and error encoding written by hand |
| OpenAPI-to-MCP generators | Tools from an existing REST API | REST granularity and human-oriented summaries; hints are not derived from what the endpoint does |
| An agent calling a REST API directly | No new server | The model must learn URLs, verbs and status codes; no tool discovery |

All of them work. The cost they share is that the tool and the operation are two artifacts
kept in sync by discipline.

## How Sincpro does it, and why

**One operation, many wires.** The operation is the Feature or ApplicationService and its
DTO. `@mcp()` is a declaration on it, beside `@rpc()`, `@grpc()` or `@rest.post(...)`. Each
gateway derives its own surface from the same typed registration, and every surface calls
`billing(dto)`. A permission, an idempotency key or a tenant filter is declared once and holds on
every wire. The REST, JSON-RPC, gRPC and MCP clients of one context never disagree on what the
operation accepts.

**Declared, not registered.** `Exposure.DECLARED` is the default: only use cases bound with
`@mcp()` or `gateway.bind(Command, McpBinding(...))` become tools. Registering a use case on the
bus publishes nothing. `Exposure.CATALOG` publishes every JSON-safe use case and logs each one.
`@internal` keeps a use case off every wire in both modes.

**Names the model APIs accept.** A tool is named by its DTO without a leading `Command` or
`Query`, in snake_case: `CommandRegisterPayment` is `register_payment`. A name is 1 to 64
characters of `A-Z a-z 0-9 _ -`. The MCP specification allows more, but the model APIs the
clients hand tools to accept only this. When two contexts derive the same name, each is
prefixed by its group (`billing_invoice`, `sales_invoice`) only there. A declared name is the
author's and is never renamed: a clash on it fails the build.

**Hints from facts.** `readOnlyHint` is true when the DTO is a read: a `ReadOnly` (a `Query`
is one) or a framework read such as `Get`. `destructiveHint` is false on a read. On a write it
is what `@mcp(destructive=...)` says, and true otherwise, which is the MCP default: the
framework cannot prove a write harmless. `idempotentHint` is true when the handler declares
`@idempotency.once`. `openWorldHint` is declared. A declaration that contradicts the DTO
(`read_only=True` on a Command, `destructive=True` on a read) fails the build. A hint is
advice to the client; it never authorizes anything.

**The description is an instruction.** The tool description is the handler's own docstring,
else the `execute` method's, else the DTO's, else the DTO's name. The inherited `Feature`
docstring is never published. Write it for the model: what the tool does, when to use it,
what it does not do. Field docstrings and `Field(description=...)` reach the input schema. A
deprecated binding prefixes the description with `DEPRECATED since …, removed on …; use …
instead.`, because MCP has no deprecation field and the description is what a model reads.

**Arguments at the top level.** The tool signature is the DTO's fields, flattened, so the model
fills `number` and `amount` directly and not a nested `payload`. A `default_factory` stays a
factory, so `uuid4` or `now` are evaluated per call.

**Failures a model can act on.** A failure is a tool result with `isError: true`. Its text
says what happened and the next step. Its structured content is the
[`Problem`](../core/failures.md#failure-classification) every wire tells: `kind`, `reason`,
`next_step`, `guidance`, `retryable`, `trace_id`. An agent switches on `next_step`, not on prose.
An internal failure says `INTERNAL` and the trace to report it by; its traceback goes to the log.

**Models as a resource.** Each bounded context that has tools publishes `metamodel://<alias>`:
the contract of every entity those tools reach, read on demand, so the agent learns field
names and operators before it writes a criteria.

**Every call as whoever called.** Over HTTP the call runs as the identity in the bearer token
FastMCP verified, or as whoever the request's credentials authenticate through the bus's
`AccessControl`. Over stdio there is no request, and the call runs as the process identity.
`server(auth=access, base_url=...)` makes FastMCP refuse a missing or invalid bearer with 401
and publish the RFC 9728 metadata.

**Off the event loop.** Each call runs on the bus's async threads, so a blocking `execute`
never stalls the MCP session. A call the client cancels sets `self.context.cancelled`.

**Both protocol eras on one endpoint.** On FastMCP 4 the server answers the handshake era
(`initialize`, 2025-11-25 and before) and the stateless era (2026-07-28, `server/discover`,
version on every request) on the same URL. `http_app(stateless_http=True)` lets replicas run
behind a balancer without affinity.

```mermaid
sequenceDiagram
    participant Agent as AI assistant
    participant Host as FastMCP server
    participant Wire as MCP wire
    participant Bus as BoundedContext
    participant F as Feature

    Agent->>Host: tools/list
    Host-->>Agent: name, description, inputSchema, annotations
    Agent->>Host: tools/call register_payment {number, amount}
    Host->>Host: validate arguments against the signature
    Host->>Wire: tool function (async)
    Wire->>Wire: identity of the call (bearer, credentials or process)
    Wire->>Bus: billing(CommandRegisterPayment) on an async thread
    Bus->>Bus: AccessControl, idempotency, tenancy, span
    Bus->>F: execute(dto)
    alt answered
        F-->>Bus: response DTO
        Bus-->>Host: dict
        Host-->>Agent: structuredContent
    else refused
        F-->>Bus: DomainError
        Bus-->>Wire: error
        Wire-->>Host: isError + Problem
        Host-->>Agent: text for the model, Problem as structuredContent
    end
```

## Executable example

Install the `mcp` extra. The blocks run top to bottom as one module. The client connects to the
server in memory: the same FastMCP server a stdio or HTTP host serves.

### The bounded context

`RegisterPayment` is declared for MCP and for JSON-RPC. `RebuildLedger` is registered on the
bus and declared nowhere.

```python
import asyncio

from fastmcp import Client

from sincpro_framework import DataTransferObject, Feature, ReadOnly, BoundedContext, entrypoints
from sincpro_framework.ddd import DomainError

billing = BoundedContext("billing", log_after_execution=False)
BALANCES = {"INV-14": 500.0}


class PaymentExceedsBalance(DomainError):
    """The payment is larger than what the invoice still owes."""


class QueryInvoiceBalance(ReadOnly):
    number: str
    """Invoice number as printed, for example INV-14."""


class InvoiceBalance(DataTransferObject):
    number: str
    balance: float


class CommandRegisterPayment(DataTransferObject):
    number: str
    amount: float
    """Amount received, in the invoice currency."""


class CommandRebuildLedger(DataTransferObject):
    pass


@billing.feature(QueryInvoiceBalance)
@entrypoints.mcp()
class InvoiceBalanceLookup(Feature):
    """Read what an invoice still owes. Use it before registering a payment."""

    def execute(self, dto: QueryInvoiceBalance) -> InvoiceBalance:
        return InvoiceBalance(number=dto.number, balance=BALANCES[dto.number])


@billing.feature(CommandRegisterPayment)
@entrypoints.mcp(title="Register a payment", destructive=False)
@entrypoints.rpc()
class RegisterPayment(Feature):
    """Register a customer payment on an open invoice. Refused when it exceeds the balance."""

    def execute(self, dto: CommandRegisterPayment) -> InvoiceBalance:
        if dto.amount > BALANCES[dto.number]:
            raise PaymentExceedsBalance(f"{dto.number} owes {BALANCES[dto.number]}")
        BALANCES[dto.number] -= dto.amount
        return InvoiceBalance(number=dto.number, balance=BALANCES[dto.number])


@billing.feature(CommandRebuildLedger)
class RebuildLedger(Feature):
    def execute(self, dto: CommandRebuildLedger) -> None:
        return None
```

### The declared surface

The gateway resolves and validates the surface before a server exists. The manifest is the
surface as data, ready for a CI snapshot.

```python
gateway = entrypoints.McpGateway([billing])

assert sorted(gateway.tool_names()) == ["invoice_balance", "register_payment"]
hints = {tool.name: tool.annotations for tool in gateway.tools()}
assert hints["invoice_balance"]["readOnlyHint"] is True
assert hints["register_payment"]["readOnlyHint"] is False
assert hints["register_payment"]["destructiveHint"] is False      # declared
assert hints["register_payment"]["title"] == "Register a payment"
assert gateway.verify() == []
assert {entry.name: entry.kind for entry in gateway.manifest()} == {
    "invoice_balance": "features.query",
    "register_payment": "features.command",
}
```

### An agent session

`tools/list`, a read, a write the domain refuses, arguments the schema refuses, and a write
that succeeds.

```python
server = gateway.server("billing-tools")


async def agent_session():
    async with Client(server) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
        assert set(tools) == {"invoice_balance", "register_payment"}
        assert tools["invoice_balance"].annotations.read_only_hint is True
        assert tools["invoice_balance"].description.startswith("Read what an invoice")
        assert tools["register_payment"].input_schema["required"] == ["number", "amount"]

        read = await client.call_tool("invoice_balance", {"number": "INV-14"})
        assert read.structured_content == {"number": "INV-14", "balance": 500.0}

        refused = await client.call_tool(
            "register_payment", {"number": "INV-14", "amount": 900}, raise_on_error=False
        )
        assert refused.is_error
        problem = refused.structured_content
        assert problem["kind"] == "domain"
        assert problem["reason"] == "PAYMENT_EXCEEDS_BALANCE"
        assert problem["next_step"] == "do_not_retry"
        assert "INV-14 owes 500.0" in refused.content[0].text

        incomplete = await client.call_tool(
            "register_payment", {"number": "INV-14"}, raise_on_error=False
        )
        assert incomplete.is_error

        paid = await client.call_tool("register_payment", {"number": "INV-14", "amount": 200})
        assert paid.structured_content == {"number": "INV-14", "balance": 300.0}


asyncio.run(agent_session())
```

### Hints never authorize

`destructive=False` tells a client it may skip a confirmation. The bus still decides who runs
the tool. Here the in-memory caller carries no credentials, so the bus refuses it, and the
refusal arrives as a `Problem` the agent acts on.

```python
from sincpro_framework.plugins.auth import AccessControl, Permission


class TreasuryPermission(Permission):
    VOID = "billing.invoice.void"


treasury_access = AccessControl[TreasuryPermission]()
treasury = BoundedContext("treasury", log_after_execution=False)


class CommandVoidInvoice(DataTransferObject):
    number: str


class Voided(DataTransferObject):
    number: str


@treasury.feature(CommandVoidInvoice)
@treasury_access.requires(TreasuryPermission.VOID)
@entrypoints.mcp(destructive=False)
class VoidInvoice(Feature):
    """Void an issued invoice."""

    def execute(self, dto: CommandVoidInvoice) -> Voided:
        return Voided(number=dto.number)


treasury_access.on(treasury)
treasury_gateway = entrypoints.McpGateway([treasury])
assert [entry.access for entry in treasury_gateway.manifest()] == ["billing.invoice.void"]


async def anonymous_call():
    async with Client(treasury_gateway.server()) as client:
        answer = await client.call_tool("void_invoice", {"number": "F-1"}, raise_on_error=False)
        assert answer.is_error
        assert answer.structured_content["kind"] == "unauthenticated"
        assert answer.structured_content["next_step"] == "authenticate"


asyncio.run(anonymous_call())
```

### The same operation on another wire

`RegisterPayment` also carries `@rpc()`. The ERP back office calls it over JSON-RPC with the
same DTO, through the same bus, and reads the balance the agent left.

```python
backoffice = entrypoints.RpcGateway({"billing": billing})
reply = backoffice.handle(
    {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "billing.register_payment",
        "params": {"number": "INV-14", "amount": 100},
    }
)
assert reply["result"] == {"number": "INV-14", "balance": 200.0}
assert gateway.addresses()["billing.CommandRegisterPayment"] == {"tool": "register_payment"}
assert backoffice.addresses()["billing.CommandRegisterPayment"] == {
    "method": "billing.register_payment"
}
```

### Serving it

stdio is what a desktop client launches. Streamable HTTP is what a hosted assistant connects to.

```text
gateway.run()                                               # stdio
gateway.run(transport="http", host="0.0.0.0", port=8000)    # Streamable HTTP at /mcp

app = gateway.server(auth=billing_access, base_url="https://mcp.example.com").http_app(
    stateless_http=True
)                                                           # ASGI app for N replicas, bearer checked
```

A desktop client configuration that launches the stdio server:

```json
{
  "mcpServers": {
    "billing": {"command": "python", "args": ["-m", "billing.entrypoints.mcp"]}
  }
}
```

## Reference

### Gateways

| Symbol | Role |
|---|---|
| `McpGateway(bounded_contexts, layers=, title="sincpro-mcp", version="1.0.0", exposure=Exposure.DECLARED, port=None)` | The declared surface of one or more buses as tools. `port` is a `McpWire` subclass that derives names its own way. |
| `.add(alias, bounded_context=None, include=, exclude=, wrap=)` | Publish one under an alias, narrowed and with wrapped runs. |
| `.group(billing, prefix=)` | The prefix used when a derived tool name clashes with another context's. |
| `.override(Command, **fields)` / `.bind(Command, McpBinding(...))` | Shape a binding / publish one without a decorator. |
| `.tools()` | `list[McpTool]`, validated; `ProgrammingError` with every reason when the surface does not hold. |
| `.tool_names()` | The settled names, prefixes applied. |
| `.surface()`, `.manifest()`, `.verify()`, `.addresses()` | The resolved surface, its inventory as `ManifestEntry` rows, the reasons it would be refused, `{"tool": name}` per Command. |
| `.server(name=None, auth=None, base_url=None)` | A FastMCP server, returned and not run. `auth` is an `AccessControl` whose providers verify bearer tokens. |
| `.run(name=None, **kwargs)` | Build and run; kwargs go to `FastMCP.run` (`transport`, `host`, `port`, `path`). stdio without `transport`. |
| `Entrypoint(billing)` | The catalog of one bus with no declaration: every JSON-safe use case, named by its DTO class (`CommandRegisterPayment`). `.include()`, `.exclude()`, `.wrap()`, `.tools()`, `.to_callables()`, `.server()`, `.run()`. |

### Declaration

| `@mcp(...)` argument | Effect |
|---|---|
| `name` | The whole tool name; never prefixed, a clash fails the build |
| `title` | `title` on the tool and in its annotations |
| `read_only` | Must agree with the DTO; derived when omitted |
| `destructive` | `destructiveHint` on a write; `True` on a read fails the build |
| `open_world` | `openWorldHint`; `False` by default |
| `deprecated` | `True`, or a `Deprecation` (`since`, `sunset`, `replacement`); said first in the description |

`McpBinding` carries the same fields for `bind` and `override`.

### Derived values

| Tool field | Source |
|---|---|
| `name` | `tool_name_of(Command)`: DTO name without `Command` / `Query`, snake_case |
| `description` | Handler docstring, else `execute` docstring, else DTO docstring, else DTO name |
| `inputSchema` | The DTO's fields as keyword arguments, Pydantic types and field descriptions included |
| `readOnlyHint` | `Operation.reads`: a `ReadOnly` or a framework read |
| `destructiveHint` | `False` on a read; declared, else `True`, on a write |
| `idempotentHint` | `@idempotency.once` on the handler |
| `openWorldHint` | Declared, `False` by default |
| `tags` | The layer (`features`, `app_services`) and the entities the operation concerns |
| `meta["x-sincpro-tenancy"]` | What tenancy does with the operation, when a `Tenancy` is on the bus |
| resource `metamodel://<alias>` | `metamodel_of(billing, operations)` for the tools of that context |

### Build refusals (`ProgrammingError`, every reason at once)

| Reason | Example |
|---|---|
| A name outside `[A-Za-z0-9_-]{1,64}` | `@mcp(name="billing.pay")` |
| One name answered by two operations after prefixing | two `@mcp(name="pay")` in two contexts |
| A hint contradicting the DTO | `read_only=True` on a Command; `destructive=True` on a read |
| A DTO with a `bytes` field declared for MCP | MCP arguments are JSON (`McpWire.carries_bytes` is `False`) |

### Failures as tool results

| Raised | `structuredContent.kind` | `next_step` |
|---|---|---|
| Arguments that do not fit the signature | none: FastMCP's validation text | none |
| A DTO validator (a `model_validator`, a cross-field rule) | `invalid` | `fix_request` |
| `Unauthenticated` | `unauthenticated` | `authenticate` |
| `PermissionDenied` | `permission_denied` | `ask_for_access` |
| A `DomainError` | `domain`, or the kind it declares | `do_not_retry` |
| An error declaring `failure_kind` | that kind | that kind's step (`retry_later` for `unavailable`) |
| Anything else | `internal`; the text tells nothing of it | `retry_later` |

Every row answers `isError: true`. Kinds and next steps are `FailureKind` and `NextStep`, shared
by every wire.

### Wire pieces

| Symbol | Module | Role |
|---|---|---|
| `McpWire` | `sincpro_framework.entrypoints.adapters.mcp` | Derives, validates and builds tools; subclass it to name differently |
| `McpTool` | same | One built tool: `name`, `title`, `description`, `annotations`, `operation` |
| `tool_name_of(Command)` | same | The derived name |

## What it does not do, and known limits

- It publishes tools and one metamodel resource per context. Prompts, other resources,
  sampling and elicitation are the project's: `server()` returns the FastMCP instance to add
  them to, with its middleware and `mount`.
- Arguments that do not fit the signature (a missing field, a wrong type) are refused by
  FastMCP before the bus runs. That refusal is FastMCP's text, without a `Problem`.
- No `outputSchema` is published. The response annotation is a declaration the bus does not
  enforce, and MCP validates an `outputSchema` at call time: a handler that returns `None` on
  one branch would start failing at the protocol layer. OpenRPC and gRPC `Describe` publish the
  response shape.
- A DTO with a `bytes` field has no tool. It stays callable in process and through remote
  execution.
- Hints are advice. A client may ignore `destructiveHint`; the bus's `AccessControl` is the only
  guard.
- Over stdio there is no per-call credential: every call runs as the identity the process
  opened.
- On FastMCP 3 the server speaks only the handshake era; a 2026-07-28 client is refused.

[MCP gateway](../../sincpro_framework/entrypoints/entrypoint/mcp.py) ·
[MCP wire](../../sincpro_framework/entrypoints/adapters/mcp/wire.py) ·
[FastMCP binding](../../sincpro_framework/entrypoints/adapters/mcp/mcp.py) ·
[Call identity](../../sincpro_framework/entrypoints/adapters/mcp/auth.py) ·
[Gateway core](../../sincpro_framework/entrypoints/entrypoint/gateway.py) ·
[MCP tests](../../tests/entrypoints/adapters/mcp/) ·
[Protocol eras test](../../tests/entrypoints/adapters/mcp/test_protocol_eras.py) ·
[Declared exposure](README.md#exposure) · [Public contracts](contracts.md) ·
[JSON-RPC](rpc.md) · [gRPC](grpc.md)
