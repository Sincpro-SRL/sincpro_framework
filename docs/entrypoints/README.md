# Entrypoints

An entrypoint turns an external request or trigger into an application execution. A gateway
selects operations from the bus catalog, resolves their wire representation, opens the execution
context, runs the operation and encodes its result or its failure. Authorization and business
policy stay with the operations they govern, so every wire enforces the same rules.

Start with [one runnable HTTP operation](first-service.md) to see what the gateway owns and what
stays in the Feature.

## Where to start

| If you came to... | Read |
|---|---|
| Run one operation over HTTP in a few minutes | [Build a service from one use case](first-service.md) |
| Publish a REST API with OpenAPI | [FastAPI](fastapi.md), then [REST resources](resources.md) |
| Give an AI agent tools over the business | [MCP](mcp.md) |
| Serve procedure-call clients | [JSON-RPC](rpc.md) or [gRPC](grpc.md) |
| Consume messages from a broker | [Queue entrypoint](queue.md) |
| Run work on a schedule or in a resident loop | [Cron](cron.md), [workers](workers.md) |
| Generate a typed client or diff the published surface | [Public catalogs and generated clients](contracts.md) |
| Call a service from Python: a test, a script, another service | [A Python client of a service](python-client.md) |
| Let a screen know that what it read is stale | [Live changes](changes.md) |
| Move a bounded context to another host | [Remote bounded contexts](remote-contexts.md) |
| Install the application on the customer's own machine, with or without internet | [Desktop](desktop.md) |
| Publish use cases on a transport the framework does not have | [A transport of your own](custom-transport.md) |
| Deploy, name the release, probe and lay out the host | [Deploy a service](deployment.md), [readiness](readiness.md) |

<a id="exposure"></a>

## One operation, many wires

Every wire publishes the same registered operations. The DTO is the operation's identity; the
gateway derives the route, the method name, the tool name or the channel from the registration
and the binding the operation declares. A REST route, a JSON-RPC method, a gRPC method and an MCP
tool for `CommandIssueInvoice` all dispatch the same Feature with the same access checks, and
every wire answers a failure from the same classification: problem details on REST, an error's
`data` on JSON-RPC, a `google.rpc.Status` on gRPC, a tool error on MCP.

A gateway publishes what its `Exposure` mode selects. `Exposure.DECLARED` publishes only the
operations with a binding for the gateway's wire; `Exposure.CATALOG` publishes every operation of
every bus it was given and logs each one. An operation marked internal is on neither. Inspect the
published surface with `python -m sincpro_framework.entrypoints routes module:gateways` or the
[service map](deployment.md#map-the-service) before treating one wire as equivalent to another.

```mermaid
flowchart LR
    HTTP["HTTP request"] --> REST["FastApiGateway"]
    Agent["AI agent"] --> MCP["McpGateway"]
    Client["RPC client"] --> RPC["RpcGateway / GrpcGateway"]
    Broker["Broker message"] --> Queue["QueueGateway"]
    Clock["Clock tick"] --> Cron["Cron / workers"]
    REST --> Bus["billing bus"]
    MCP --> Bus
    RPC --> Bus
    Queue --> Bus
    Cron --> Bus
    Bus --> Here["Feature, in this process"]
    Bus -. "hosted_by / context_map" .-> There["Feature, on another host"]
```

Authentication at ingress establishes who is calling. Operation policy decides what that caller
may do. Where the operation runs, here or on another host, is configuration that no wire sees.

## Choose a surface

| Entrypoint | Responsibility | Specification |
|---|---|---|
| FastAPI | REST resources, client problems and OpenAPI 3.1 | [FastAPI](fastapi.md), [resources](resources.md) |
| Starlette REST | Existing minimal HTTP integration | [Starlette REST](rest.md) |
| JSON-RPC | Procedure calls and OpenRPC discovery | [JSON-RPC](rpc.md) |
| gRPC | Unary service calls, metadata, reflection and health | [gRPC](grpc.md) |
| MCP | Tool discovery, invocation, model resources and structured results | [MCP](mcp.md) |
| Queue | Inbound message dispatch, inbox and delivery settlement | [Queues](queue.md) |
| Cron and worker processes | Scheduled invocation and lifecycle of resident loops | [Cron](cron.md), [Workers](workers.md) |
| Open host | A bounded context served to other services over gRPC or HTTP | [Remote bounded contexts](remote-contexts.md) |
| Desktop | The whole application as a program on one machine: its window, its updates and its data | [Desktop](desktop.md) |

[Contracts and generation](contracts.md) covers the public metadata. [Deployment](deployment.md)
covers topology, release identity, mounting and service boundaries. [Readiness](readiness.md)
covers the probe contract. [Live changes](changes.md) explains how authorized clients recover
freshness.

## Every page in Entrypoints

| Page | Read it when |
|---|---|
| [Build a service from one use case](first-service.md) | You want the smallest runnable service. |
| [FastAPI](fastapi.md) | Operations become REST routes with OpenAPI. |
| [REST resources](resources.md) | A family of operations shares one REST resource. |
| [Starlette REST](rest.md) | A service already runs the minimal Starlette integration. |
| [JSON-RPC](rpc.md) | Clients call named procedures and read OpenRPC. |
| [gRPC](grpc.md) | Clients call unary gRPC methods with reflection and health checks. |
| [MCP](mcp.md) | An AI agent discovers and calls operations as tools. |
| [Queue entrypoint](queue.md) | A broker message dispatches a use case and is settled. |
| [Cron](cron.md) | A schedule invokes an operation. |
| [Workers](workers.md) | A process runs and stops long-lived loops. |
| [Public catalogs and generated clients](contracts.md) | A client is generated from, or checked against, the published surface. |
| [Live changes](changes.md) | Clients must learn that a view they read is stale. |
| [Remote bounded contexts](remote-contexts.md) | A context runs on another host with the same call. |
| [Liveness and readiness](readiness.md) | The orchestrator decides between restarting and withdrawing traffic. |
| [Deploy a service](deployment.md) | You place contexts, name the release, probe and lay out the host. |
| [Desktop](desktop.md) | The application is installed on the customer's machine, and updated there. |
| [A transport of your own](custom-transport.md) | A command line, a provider's webhooks or a machine's protocol runs the use cases. |

[Core](../core/README.md) · [Application components](../application_components/README.md) ·
[Documentation home](../README.md)
