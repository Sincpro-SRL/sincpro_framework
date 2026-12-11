# Application capabilities

An application capability adds behavior to use cases or coordinates several operations. It can
use the core's execution context, dependency registration and hooks while retaining its own
state model and failure contract. Choose capabilities at the bounded-context composition root.

| Capability | Owns | Composes with | Details |
|---|---|---|---|
| Authentication and authorization | Resolving an identity, evaluating access and obtaining credentials for outbound calls | Entrypoint, security, operation policy and providers | [Auth](../../auth/README.md), [identity, sessions and tenants](identity.md) |
| Sessions | Identifiers and the lifecycle of state between calls | Context store and the host's login flow | [Sessions](../../core/sessions.md) |
| Tenancy | Tenant selection and declared isolation behavior | Identity, context, data filters and repositories | [Tenancy](../../tenancy/README.md) |
| Drafts | Scoped, versioned working state between calls | Execution context and a draft store | [Drafts](drafts.md) |
| Interactions | A client-driven process with a shared state and operations | Bus, context ownership, concurrency, timers and notices | [Interactions](../../interactions/README.md) |
| Pipelines | An application workflow made of named steps and recorded runs | ApplicationService, Features, retry and run storage | [Pipelines](../../core/pipelines.md) |
| Events and delivery | Publishing, routing and consuming messages | Domain changes, repository commit and subscriber or gateway | [Events and integration](events.md) |
| Cache and idempotency | Reuse of reads or results within a declared scope | Interceptors, context stores, invalidation and optional transaction-backed records | [Caching and idempotency](../../caching/README.md) |
| Observability | Logs, traces, metrics and error reporting | Execution identities and reporting adapters | [Observability](../../observability/README.md) |

A composed service can use an in-process Feature, a context-backed draft and a SQL repository
without adding every capability. For what crosses a boundary when combining them, read
[execution context](../core/execution-context.md#scope) and [entrypoints](../entrypoints/README.md).
