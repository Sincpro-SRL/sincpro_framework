# Entrypoints

An entrypoint starts application execution in response to a call, message or scheduled trigger.
Choose it for the external contract. The application keeps its operation definitions and
business rules inside its bounded contexts.

<a id="gateway-contract"></a>

## Gateway contract

A gateway selects operations from the bus catalog using its exposure rules. It handles the
transport's operation identifiers, input and response shapes, and failure rendering. The
entrypoint can authenticate a caller and open the flow. The bus executes the selected use case
with its configured policies and dependencies. A published descriptor establishes which operation
a caller can address. Runtime authorization decides whether that caller may execute it.

| Entry | What it owns | Reference |
|---|---|---|
| REST | Paths, methods, HTTP responses and OpenAPI | [FastAPI gateway](../../entrypoints/fastapi.md), [resource conventions](../../entrypoints/resources.md) |
| JSON-RPC and gRPC | Procedure names, protocol envelopes and error representation | [JSON-RPC](../../entrypoints/rpc.md), [gRPC](../../entrypoints/grpc.md) |
| MCP | Tool discovery, operation schemas and responses | [MCP](../../entrypoints/mcp.md) |
| Broker consumer | Decode, route, settle and retry according to the queue contract | [Queue gateway](../../entrypoints/queue.md) |
| Scheduler and worker | Decide when to start work and manage the host process lifecycle | [Cron](../../cron/README.md), [process](../../process/README.md) |

Use [gateway integration](../../entrypoints/integration.md) for catalog composition and exposure.
Use the [execution specification](../core/execution.md#hooks-and-failure) for behavior inside
the bus and [integration](../application/events.md) for the lifecycle of outbound or inbound messages.

## Verify the public surface

Inspect the configured gateway's published routes or manifest. Check an allowed call, a denied
call and malformed input through the actual adapter. Compare the published contract when changing
operation inputs or outputs. For Python and transport APIs, the contrast is observable in the
[exposure tests](../../../tests/entrypoints/test_exposure_manifest_and_wire.py),
[FastAPI call-path tests](../../../tests/entrypoints/adapters/fastapi/test_fastapi_call_path.py)
and [client contract tests](../../../tests/entrypoints/test_client_contract.py).
