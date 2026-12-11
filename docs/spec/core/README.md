# Core

The core gives an application a vocabulary for domain behavior and a runtime for executing use
cases. It owns dispatch, scope, dependencies, control hooks and failure classification. An
application can exercise that runtime through direct calls before choosing a gateway or a provider.

| Concern | Framework surfaces | Start here |
|---|---|---|
| Domain model | Entities, value objects, domain events and repository ports | [Persistence and model](../persistence.md), [domain metamodel](../../ddd/metamodel.md) |
| Use cases and composition | `UseFramework`, `Feature`, `ApplicationService`, dependency registration | [Use-case execution](execution.md) |
| Execution identity and context | Scope tree, correlation, causation, context providers and stores | [Execution context](execution-context.md) |
| Control hooks | Requirements, interceptors and error handlers | [Execution hooks and failure](execution.md#hooks-and-failure) |
| Failure vocabulary | Error types and `failure_kind` | [Exception reference](../../core/exceptions.md) |

DDD describes ownership of business decisions. The bus describes execution. A Feature can load an
entity and call its business operation inside a transaction. The domain model owns the business
rule, the Feature supplies the application policy and the repository controls database writes.

Use [application capabilities](../application/README.md) when a use case needs state across
requests or repeated behavior across operations. Use [entrypoints](../entrypoints/README.md)
when it needs a network interface, consumer or clock.
