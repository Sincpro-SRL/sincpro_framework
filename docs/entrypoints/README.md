# Entrypoints: the bus catalog, exposed

A `UseFramework` already knows every DTO it answers and what each one means. The entrypoints
publish that catalog over a transport without the domain learning about the transport.

| Page | What it answers |
|---|---|
| [Integration](integration.md) | what every wire shares: N buses automatically, `include` / `exclude` / `layers` / `internal`, the app or server handed back for the project's middleware |
| [Hosting](hosting.md) | where each door lives on a product's host — `/api/rest/v1`, `/api/mcp`, `/api/files`, `/api/media`, the web at `/` — and why one host, not an `api.` subdomain |
| [Entity tags](entity-tags.md) | `@entity_tags(Issue, Project)`: the entities a use case concerns, a category every wire adds to its tags and every reader of the catalog groups by — nothing runs differently |
| [Liveness and readiness](readiness.md) | `/healthz` and `/readyz` on every wire: checks a service registers by name — a binary, a key, a store — each bounded in time, a failing one answered 503 naming it |
| [REST on FastAPI](fastapi.md) | `FastApiGateway`, the REST host: `@rest...` on the existing handlers, one `app.py`, RFC 9457 problems, hand-written routes through `bus_call`, files as base64 |
| [REST resources](resources.md) | `@rest.resource("/orders")`: a component's operations at one base, each route from one table; a route a DTO says wins; `python -m sincpro_framework.entrypoints routes app:api` prints what is served |
| [A stream of changes](changes.md) | `GET /changes?topic=…` on both REST hosts: the application tells a `ChangeNotice` where the context is saved, the wire opens each topic by its read as the caller and carries the notices, the client reads again — any replica |
| [REST (Starlette, frozen)](rest.md) | `RestGateway`: the minimal host older services use; no new features |
| [JSON-RPC 2.0](rpc.md) | `entrypoint_rpc`: one or more instances as JSON-RPC methods, discovery through OpenRPC 1.4 |
| [gRPC](grpc.md) | `entrypoint_grpc`: the same catalog as unary gRPC services over `google.protobuf.Struct`, reflection for discovery |
| [Bounded contexts across services](bounded-contexts-across-services.md) | the context map: a bounded context hosted by another service that runs the same code, over gRPC or HTTP — and `serve(...)`, its Open Host Service; `sincpro_framework.remote_execution` |
| [MCP](mcp.md) | `entrypoint_mcp`: Features and ApplicationServices as MCP tools; docstrings are the LLM's context |
| [MCP, a real use case](mcp-use-case.md) | The pattern evaluated against the SIAT SOAP SDK Sincpro ships |
| [Queue](queue.md) | `QueueGateway`: Commands and events consumed from a broker |

Every discovery document — OpenAPI, OpenRPC, MCP's `metamodel://<context>` resource — carries
the contract of each entity an exposed operation reads or answers (JSON Schema with `x-sincpro`),
tagged by its content (`ETag`, `304`); a read answers only the version of its model
(`model_version`). How it is published and consumed: [ddd/metamodel.md](../ddd/metamodel.md).

They are extras: `[fastapi]`, `[rest]`, `[rpc]`, `[grpc]`, `[mcp]` and `[faststream]`. A service that only runs a bus installs none of them.

A program that stays up and runs loops lives here too, but it is not a wire:
[process/](../process/README.md) (`sincpro_framework.entrypoints.entrypoint.workers`).

For the distinction between public Python contracts, transport entrypoints and process composition,
see [PRD_25](../prd/PRD_25_context-composition-and-durable-delivery.md). This assessment also records
which exposure facts are inferable today and which delivery policies must remain explicit.
