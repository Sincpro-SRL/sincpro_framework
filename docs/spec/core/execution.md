# Use-case execution

A bounded context registers the input DTOs its use cases accept and the dependencies those use
cases need. Calling the context dispatches the DTO in an execution scope. Direct calls, Features
used by an ApplicationService and calls from a gateway use that execution model.

<a id="dispatch"></a>

## Dispatch

- A **Feature** handles an operation. Its code can invoke domain behavior and choose a repository
  unit of work. The Feature abstraction itself supplies no database transaction.
- An **ApplicationService** coordinates work and can invoke Features through the Feature bus.
  Each Feature invocation has its own execution identity and belongs to the parent flow.
- **`UseFramework`** registers dependencies and handlers and exposes the context's execution
  surface. A transport can publish an exposed operation from its catalog.

Dependencies such as a repository, provider client or clock are composed at the bounded-context
boundary. Execution data such as caller, tenant and correlation is supplied through
[execution context](execution-context.md#scope). A DTO carries the inputs declared by the operation.

<a id="hooks-and-failure"></a>

## Hooks and failure

Providers derive context values and requirements can refuse an operation if a required value is
missing. Interceptors wrap the handler and may affect execution or its result. Error handlers can
translate or answer a raised error at their configured scope. Execution observations report work
along that path. Their delivery contract is distinct from persisted domain events and broker
settlement.

| Question | Contract or implementation |
|---|---|
| In what order are the hooks invoked? | [Execution path](../../core/execution-path.md) and [bus](../../../sincpro_framework/bus.py) |
| How are Features and ApplicationServices constructed? | [Use-case reference](../../core/features.md) and [abstractions](../../../sincpro_framework/sincpro_abstractions.py) |
| How do nested calls retain identity? | [Execution identity tests](../../../tests/context/test_executions.py) |
| What can an error handler answer? | [Error handlers](../../core/error-handlers.md) and [error handler implementation](../../../sincpro_framework/error_handler.py) |
| How does a failure reach a remote caller? | [Entrypoints](../entrypoints/README.md#gateway-contract) and [cross-wire failure tests](../../../tests/entrypoints/test_failures_across_wires.py) |
