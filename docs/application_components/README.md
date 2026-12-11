# Application components

Application components package recurring behavior around the core. A component can answer a
family of DTOs, expose a context-backed facility, or connect a repository or execution process
to an external provider. Its composition decides what the service enables.

| Area | Components and their responsibility |
|---|---|
| **Records** | [Record operations](records.md) turns model metadata and repository operations into read, edit and import use cases. [Drafts](drafts.md) stores unfinished form state. [Dry-run commands](dry-run.md) let callers inspect proposed effects. |
| **Long-running work** | [Interactions](interactions.md) lets clients drive scoped, versioned state across calls. [Pipelines](pipelines.md) records ordered server-run steps. |
| **Identity** | [Authentication and authorization](identity/README.md), [OAuth clients](identity/oauth-client.md), [identity providers](identity/authentication.md), [grants](identity/grants.md), [accounts](identity/accounts.md), [sessions](identity/sessions.md) and [tenancy](identity/tenancy.md). |
| **Messaging** | [Events](events.md) separates domain facts from delivery. [Brokers](brokers.md) connect publishers and subscribers. [Conversations](conversations.md) composes record activity and messaging. |
| **Coordination** | [Cache and idempotency](reliability/cache-idempotency.md), [leases](reliability/leases.md), [circuit breakers](reliability/circuit-breaker.md), [rate limits](reliability/rate-limits.md). |
| **Operational extensions** | [Analytics](analytics.md), [object storage](object-storage.md), [AWS](aws.md), [observability](observability.md), [runtime use cases](runtime-use-cases.md) and [registry](registry.md). |

Choose the consistency and failure behavior before the provider. A local store can be a valid
choice for one process. A component that coordinates replicas must share the appropriate
backend, partition keys and configuration across those replicas. See
[store selection](../core/context.md#store-selection) and the specific component's guarantees.

## Choose how work continues

| User or system need | Start with | Boundary to verify |
|---|---|---|
| Keep unfinished values while an editor is closed | [Drafts](drafts.md) | Owner, lifetime and version |
| Run one business operation with fully supplied inputs | [A Feature](../core/features.md) | Access decision and unit of work |
| Coordinate several client calls over versioned state | [Interactions](interactions.md) | Owner, join policy and competition between callers |
| Run a server-owned sequence that can be resumed | [Pipelines](pipelines.md) | Run identity, step state and effects that can be repeated |
| Tell another system about a committed change | [Events and delivery](events.md) | Persisted fact, publication and duplicate handling |

Use the [integration checks](operate.md) to verify a deployment across the boundaries it composes.
