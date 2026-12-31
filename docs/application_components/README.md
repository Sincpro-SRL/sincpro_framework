# Application components

Application components package behavior that many services need and that no single use case
should rebuild: record operations, drafts, client-driven workflows, server-run pipelines, events
and their delivery, identity, coordination across replicas and observability. A component
answers a family of DTOs, exposes a context-backed facility such as `self.context.drafts()`, or
connects a repository or a process to an external provider. The composition root decides which
components a service enables and which store backs each one.

## Where to start

| If you came to... | Read |
|---|---|
| Give a model its list, detail, edit and import operations | [Record operations](records.md) |
| Keep a user's unfinished form between requests | [Drafts](drafts.md) |
| Let a caller preview a command before it commits | [Preview a command](dry-run.md) |
| Let several clients drive one shared state across calls | [Interactions](interactions.md) |
| Run an ordered, resumable sequence of steps on the server | [Pipelines](pipelines.md) |
| Tell other contexts and systems that something happened | [Domain events and delivery](events.md), then [brokers](brokers.md) |
| Attach a timeline of messages to a record | [Record conversations](conversations.md) |
| Decide who is calling and what they may do | [Authentication and authorization](identity/README.md) |
| Keep one effect when a caller retries | [Idempotency](reliability/idempotency.md) |
| Call another service without waiting forever or doing a write twice | [HTTP client](reliability/http-client.md) |
| Stop calling a dependency that keeps failing | [Circuit breakers](reliability/circuit-breaker.md) |
| Follow a request in traces, logs, errors and metrics | [Observability](observability.md) |
| Prove a composition before release | [Verify a composed service](operate.md) |
| Test the real application and change what a dependency answers | [Test environment](test-environment.md) |
| Read how each context is built and how the contexts meet | [Architecture map](architecture-map.md) |

## How components relate to the core

A component never replaces the bus. It registers ordinary operations on a context, reads the
execution context and stores its state behind a port. The question that decides each choice is
the same one: who owns the state, how long it lives, and what a second replica reads.

```mermaid
flowchart LR
    Caller --> Bus["Bounded context bus"]
    Bus --> Own["Project's Features"]
    Bus --> Comp["Component operations: Get, Search, Edit, Interaction methods"]
    Own --> Facility["Context facilities: drafts, cache, leases, sessions"]
    Comp --> Facility
    Facility --> Store["Store chosen by the composition: memory, Redis, SQL, DynamoDB"]
    Own --> Events["Domain events"]
    Events --> Delivery["Publisher, queue, broker"]
```

Choose the consistency and failure behavior before the provider. A local store is a valid choice
for one process. A component that coordinates replicas shares the backend, partition keys and
configuration across those replicas. See [store selection](../core/context.md#store-selection)
and the specific component's guarantees.

## Components by area

| Area | Components and their responsibility |
|---|---|
| **Records** | [Record operations](records.md) turns model metadata and repository operations into read, edit and import use cases. [Drafts](drafts.md) stores unfinished form state. [Preview a command](dry-run.md) lets callers inspect proposed effects. |
| **Long-running work** | [Interactions](interactions.md) lets clients drive scoped, versioned state across calls. [Pipelines](pipelines.md) records ordered server-run steps. |
| **Identity** | [Authentication and authorization](identity/README.md), [authentication](identity/authentication.md), [authorization server](identity/authorization-server.md), [credentials for outgoing calls](identity/oauth-client.md), [grants](identity/grants.md), [accounts](identity/accounts.md), [sessions](identity/sessions.md) and [tenancy](identity/tenancy.md). |
| **Messaging** | [Events](events.md) separates domain facts from delivery. [Brokers](brokers.md) connect publishers and subscribers. [Conversations](conversations.md) composes record activity and messaging. |
| **Coordination** | [Cache](reliability/cache.md), [idempotency](reliability/idempotency.md), [leases](reliability/leases.md), [HTTP client](reliability/http-client.md), [circuit breakers](reliability/circuit-breaker.md), [rate limits](reliability/rate-limits.md). |
| **Observability** | [Observability](observability.md), [metrics and attributes of a use case](metrics.md). |
| **Operational extensions** | [Analytics](analytics.md), [object storage](object-storage.md), [AWS](aws.md), [runtime use cases](runtime-use-cases.md), [registry](registry.md), [verification](operate.md), the [test environment](test-environment.md) and the [architecture map](architecture-map.md). |

<a id="choose-how-work-continues"></a>

## Choose how work continues

| User or system need | Start with | Boundary to verify |
|---|---|---|
| Keep unfinished values while an editor is closed | [Drafts](drafts.md) | Owner, lifetime and version |
| Run one business operation with fully supplied inputs | [A Feature](../core/features.md) | Access decision and unit of work |
| Coordinate several client calls over versioned state | [Interactions](interactions.md) | Owner, join policy and competition between callers |
| Run a server-owned sequence that can be resumed | [Pipelines](pipelines.md) | Run identity, step state and effects that can be repeated |
| Tell another system about a committed change | [Events and delivery](events.md) | Persisted fact, publication and duplicate handling |

## Every page in Application components

| Page | Read it when |
|---|---|
| [Record operations](records.md) | A model needs standard reads, edits or imports. |
| [Drafts](drafts.md) | Working values must survive between calls without touching the business record. |
| [Preview a command](dry-run.md) | A caller must see effects before committing. |
| [Interactions](interactions.md) | Clients drive a shared state through several operations. |
| [Pipelines](pipelines.md) | The server owns step order, retries and waiting. |
| [Domain events and delivery](events.md) | A committed fact must reach other contexts or systems. |
| [Publish over a broker](brokers.md) | Events cross a process through Kafka, RabbitMQ, Redis or NATS. |
| [Record conversations](conversations.md) | A record carries messages, followers and an activity timeline. |
| [Authentication and authorization](identity/README.md) | Any operation needs an identity or a permission. |
| [Authentication](identity/authentication.md) | The service accepts JWTs, API keys, signed notices or service tokens. |
| [Authorization server](identity/authorization-server.md) | An application of somebody else acts for your users, as an assistant that connects to an MCP server does. |
| [Credentials for the calls a service makes](identity/oauth-client.md) | The service calls an API that needs a token. |
| [Roles and permissions](identity/grants.md) | Permissions are given through roles, and an administrator changes them. |
| [Accounts of the service](identity/accounts.md) | The service has users of its own, with a password. |
| [How callers stay signed in, and in which company they work](identity/choosing.md) | You are deciding between stateless, revocable and provider-checked tokens, or who chooses the tenant. |
| [Sessions](identity/sessions.md) | A sign-in lasts while it is used, and ends at once. |
| [Tenancy](identity/tenancy.md) | Records and calls are scoped to a tenant. |
| [Cache](reliability/cache.md) | An answer is computed again and again. |
| [Idempotency](reliability/idempotency.md) | A write may be sent twice and must run once. |
| [Call another service over HTTP](reliability/http-client.md) | An adapter calls an HTTP API. |
| [Circuit breakers](reliability/circuit-breaker.md) | A dependency fails repeatedly. |
| [Rate limiting](reliability/rate-limits.md) | Callers or a provider quota must be bounded. |
| [Leases](reliability/leases.md) | Exactly one replica must own a job for a while. |
| [Observability](observability.md) | You need traces, logs, errors and metrics that correlate. |
| [Measure a use case, and describe each run](metrics.md) | You count what the business asks, or write a value of one run on its trace. |
| [Analyse and export what a query answers](analytics.md) | A query is analysed without asking again, or written whole to a file. |
| [Files](object-storage.md) | A record has a file: uploads, links that end, pictures and public files. |
| [AWS adapters](aws.md) | The deployment runs on AWS services. |
| [Load use cases while the service runs](runtime-use-cases.md) | A use case is stored in a table and answers with no release. |
| [Bounded-context registry](registry.md) | A composition root collects and discovers its contexts. |
| [Verify a composed service](operate.md) | A composition must be proven before release. |
| [Test environment](test-environment.md) | A test drives the real application, from pytest, a browser suite or on staging. |
| [Architecture map](architecture-map.md) | A design review needs each context's use cases, aggregates, rules, events and integrations, and the patterns they use. |

[Core](../core/README.md) · [Entrypoints](../entrypoints/README.md) · [Documentation home](../README.md)
