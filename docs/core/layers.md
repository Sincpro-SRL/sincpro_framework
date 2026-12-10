# Layers, components and decorators: reading a project

A Sincpro service is four layers. A project writes the use cases and the domain; the framework
brings the entrypoints and a set of **application components** — built-in, high level, each
answering many DTOs — that a project configures instead of writing them again.

```text
entrypoint              FastApiGateway, RpcGateway, McpGateway, a queue, a cron
   │                    decides: how a call arrives and how its answer leaves (verb, path, tool)
   ▼
application components  EntityReads · EntityEdits · EntityImports · EntityConversation ·
   │                    Interaction · Pipeline
   │                    decides: a whole behaviour of one entity or one process — its DTOs,
   │                    their roles, the defaults a project overrides
   ▼
use cases               Feature (one thing, atomic) · ApplicationService (orchestrates Features)
   │                    decides: what the business does for one Command
   ▼
domain                  Entity, value objects, DomainEvent, the repository's port
                        decides: what is true, and what may never happen
```

A component sits where a use case sits — it is a `Feature` or an `ApplicationService`, registered
on the bus by the DTOs it answers — and is above them in what it decides: a conversation is eight
operations, an interaction at least five. What it answers is what its DTOs say: each DTO's base
gives it a **role** (`get`, `search`, `edit`, `timeline`, `post_message`, …), and the role decides
how every wire publishes it.

## The components

| Component | What it answers | Its page |
|---|---|---|
| `EntityReads[T]` | `Get`, `GetMany`, `LiteralSearch`, `Search`, `DomainEvents`, `PreviewEntity`, `Export` | [persistence](../persistence/README.md) |
| `EntityEdits[T]` | every read, and `Edit`, `Delete`, `Archive`, `Restore`, `Purge` | [drafts](drafts.md), [persistence](../persistence/README.md) |
| `EntityImports[T]` | `Import` from CSV, JSON, Excel | [persistence](../persistence/README.md) |
| `EntityConversation[T]` | a record's messages: `Timeline`, `PostMessage`, `EditMessage`, `ChangeMessage`, `ReactToMessage`, `MessageRevisions`, `FollowConversation`, `MarkConversationRead` | [conversations](../conversations/README.md) |
| `Interaction[State]` | `start`, `read`, `list`, `heartbeat`, `presence` (methods of the base) and every method its class writes | [interactions](../interactions/README.md) |
| `Pipeline` | the steps of a plan the server walks, resumed where it failed | [pipelines](pipelines.md) |

[Choosing](choosing.md) says which one a job needs; [components/](../components/README.md) has one
page per component, each in the same eight parts.

## Every decorator, in one table

| Decorator | On | What it registers | What it derives | Where to read the result |
|---|---|---|---|---|
| `@bus.feature(Dto)` / `@bus.feature([…])` | a `Feature`, a component | the handler of each DTO on the bus | nothing | `bus.handlers()` |
| `@bus.app_service(Dto)` | an `ApplicationService`, a `Pipeline` | the same, in the application layer | nothing | `bus.handlers()` |
| `@bus.interaction` | an `Interaction` | every operation of the class: its methods and the base's | one DTO per base operation, named after the class (`BuyTicket.Read`, the class `BuyTicketRead`) | `BuyTicket.declaration` |
| `@rest.resource("/orders")` | a component | the base its operations are served under | each operation's verb and path from its role | `routes`, OpenAPI, the contract |
| `@rest.get/post/put/patch/delete(path)` | a handler or a DTO | that route — on a DTO it wins over its handler's | `status` 204 for an answer of `None` | `routes` |
| `@rest()` | a Feature of one DTO | a route | `POST /<dto-name>`, `GET` for a `ReadOnly` | `routes` |
| `@rpc()` · `@grpc()` · `@mcp()` · `@queue.…` | a handler | the operation on that wire | its name from the DTO | the gateway's `manifest()` |
| `@internal` | a handler or a DTO | on no wire, whatever a gateway includes | — | `routes` does not list it |
| `@auth.requires(...)` · `@auth.authenticated` | a handler | who may call it | — | the `access` column of `routes` |
| `@tenancy.isolated` · `@tenancy.required` · `@tenancy.without_tenant` · `@tenancy.each_tenant` | a handler | what the tenant does to it | — | `Tenancy.of(bus).describe()` |
| `@entity_tags(Order)` | a handler or a DTO | the entities it concerns | the tags of a wire | the contract |

## Reading a project, in order

What a newcomer — or an AI asked to change the service — reads, and what each step answers:

1. **The bounded contexts** (`contextos.py`, `domains/*/infrastructure/framework.py`): one
   `UseFramework` each, and what it shares with the others.
2. **A bus's dependencies** (`dependencies.py`): what its handlers are given, typed.
3. **Its components and use cases** (`services/`, `features/`): each class's decorators say what it
   answers and how it is published — the table above.
4. **What it serves**: ask the running project (below) instead of reading the derivation.
5. **What it tells**: its events (`DomainEvent` subclasses), its change notices (a read's `topic`),
   where its context is saved and which channel wakes its replicas (`store_context_in`).

## Ask the project what it serves

| Question | Ask |
|---|---|
| Which routes, verbs, DTOs, handlers, access? | `python -m sincpro_framework.entrypoints routes app.http:api` |
| What would a client generate from? | `python -m sincpro_framework.entrypoints export-client-contract app.http:gateways out/` |
| What will hurt at runtime? | `conversations.find_problems(bus)`, `interactions.find_problems(bus)`, `Tenancy.of(bus).find_problems()`, `api.find_problems()` (a component on derived paths) |
| Does the surface hold? | `gateway.verify()` — every reason it would be refused, nothing raised |
