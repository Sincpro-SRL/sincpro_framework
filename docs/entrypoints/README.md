# Entrypoints

An entrypoint turns an external request or trigger into an application execution. The
gateway selects operations from the bus catalog, resolves the wire representation, opens the
flow and encodes its result. The application keeps authorization and business policy with the
operations they govern.

<a id="exposure"></a>

Start with [one runnable HTTP operation](first-service.md) to see what the gateway owns
and what stays in the Feature.

## Choose a surface

| Entrypoint | Responsibility | Specification |
|---|---|---|
| FastAPI | REST resources, client problems and OpenAPI | [FastAPI](fastapi.md), [resources](resources.md) |
| Starlette REST | Existing minimal HTTP integration | [Starlette REST](rest.md) |
| JSON-RPC | Procedure calls and OpenRPC discovery | [JSON-RPC](rpc.md) |
| gRPC | Unary service calls, metadata and reflection | [gRPC](grpc.md) |
| MCP | Tool discovery, invocation, model resources and structured results | [MCP](mcp.md) |
| Queue | Inbound message dispatch and delivery settlement | [Queues](queue.md) |
| Cron and worker processes | Scheduled invocation and lifecycle of resident loops | [Cron](cron.md), [Workers](workers.md) |

Catalog selection combines the gateway and registration declarations. Inspect the actual
manifest and discovery output before treating a wire as equivalent to another. Authentication
at ingress establishes who is calling. Operation policy decides what that caller can do.

[Contracts and generation](contracts.md) covers the public metadata. [Deployment](deployment.md)
covers mounting and service boundaries. [Readiness](readiness.md) covers the probe contract.
[Live changes](changes.md) explains how authorized clients recover freshness.
