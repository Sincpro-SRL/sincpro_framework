# Sincpro Framework documentation

This folder holds two things. A short **handbook**, this page and the three section READMEs,
explains what the framework is, the architectural stance behind it and where each concern lives.
The **component pages** are the reference: each one explains a component's problem, the industry
concept behind it, how Sincpro implements it and why, an example that runs, and its exact public
API.

Start with the [project README](../README.md) for the architectural rationale, a worked payment
example and a tour of the framework. For a runnable HTTP walkthrough, see
[build your first service](entrypoints/first-service.md).

## Where to start

| If you came to... | Read |
|---|---|
| **Understand what the framework is** (first day, any role) | [What the framework is](#what-the-framework-is), then [application architecture](core/application-architecture.md) |
| **Run something now** | [Build a service from one use case](entrypoints/first-service.md) |
| Model a business domain: entities, aggregates, value objects, money | [Domain model](core/domain.md), [money](core/money.md), [language](core/language.md) |
| Write a use case and understand what happens when it runs | [Features and ApplicationServices](core/features.md), [execution lifecycle](core/execution.md) |
| Persist aggregates and query them | [Persistence](core/persistence/README.md), then the [billing repository guide](core/persistence/guide.md) |
| Decide what commits together, and handle concurrency | [Transactions, concurrency and recovery](core/persistence/transactions.md) |
| Know who is calling from anywhere, and choose where the cache, the drafts, the sessions and the rest are saved | [Execution context](core/context.md) |
| Classify and answer failures | [Failures and error handlers](core/failures.md) |
| Publish operations over HTTP | [REST](entrypoints/rest.md), [REST resources](entrypoints/resources.md) |
| Give an AI agent tools over the business | [MCP](entrypoints/mcp.md) |
| Serve JSON-RPC or gRPC clients | [JSON-RPC](entrypoints/rpc.md), [gRPC](entrypoints/grpc.md) |
| Tell other contexts and systems that something happened | [Domain events and delivery](application_components/events.md), [brokers](application_components/brokers.md), [queue entrypoint](entrypoints/queue.md) |
| Run scheduled or background work | [Cron](entrypoints/cron.md), [workers](entrypoints/workers.md), [pipelines](application_components/pipelines.md) |
| Keep unfinished form values, or drive a workflow across calls | [Drafts](application_components/drafts.md), [interactions](application_components/interactions.md) |
| Attach messages and activity to a record | [Record conversations](application_components/conversations.md), [record operations](application_components/records.md) |
| Authenticate callers, authorize operations, isolate tenants | [Authentication and authorization](application_components/identity/README.md), [tenancy](application_components/identity/tenancy.md) |
| Call another service over HTTP | [HTTP client](application_components/reliability/http-client.md), [Python client of a Sincpro service](entrypoints/python-client.md) |
| Survive retries, duplicates and failing dependencies | [Idempotency](application_components/reliability/idempotency.md), [circuit breakers](application_components/reliability/circuit-breaker.md), [rate limits](application_components/reliability/rate-limits.md), [leases](application_components/reliability/leases.md) |
| See what a service does in production | [Observability](application_components/observability.md), [metrics](application_components/metrics.md), [execution signals](core/signals.md) |
| Move a bounded context to its own service | [Remote bounded contexts](entrypoints/remote-contexts.md), [deploy a service](entrypoints/deployment.md) |
| Install the application on the customer's own machine, with or without internet | [Desktop](entrypoints/desktop.md) |
| Test the real application: prepare data, patch a dependency for one test, read what ran — from pytest, a browser suite or on staging | [Test environment](application_components/test-environment.md) |
| Deploy, probe and verify a service | [Deploy a service](entrypoints/deployment.md), [readiness](entrypoints/readiness.md), [verify a composed service](application_components/operate.md) |
| Generate a typed client from the deployed surface | [Public catalogs and generated clients](entrypoints/contracts.md) |
| Change the framework or its documentation | [Maintain the documentation](core/documentation.md) |
| Find where a name is imported from and what it is | [Public names](public-names.md) |
| Find the book, pattern or specification behind a component | [Industry sources](core/references.md#bibliography) |

<a id="what-the-framework-is"></a>

## What the framework is

Sincpro Framework is a Python library for building business services: invoicing, payments,
inventory, ticketing, ERP extensions. It gives every service the same shape, so an engineer who
has read one Sincpro service can read the next.

**One typed operation.** Every piece of business work is an operation: an input DTO, a handler
that runs it (a `Feature`, or an `ApplicationService` that coordinates Features) and a typed
response. The DTO is the operation's identity and contract. A test, a REST route, an MCP tool, a
queue message and a cron tick all end in the same call: `billing(CommandPostInvoice(...))`.

**One bus per bounded context.** A `UseFramework` instance is a bounded context in the sense of
Domain-Driven Design: it owns its vocabulary, its rules and its data. The bus registers the
context's operations, builds their dependencies and runs every call through the same path:
context, access checks, interceptors, handler, error handlers and observation.

**One memory of what is running.** The [context](core/context.md) knows who is calling, for which company, in
which language and as part of what, and any code reads it with nothing passed to it. What outlives a call is
saved where the context says: the cache, the drafts, the sessions, the leases and the rest, with the owner of
each taken from who is calling. One line puts all of it in the store that every replica shares, and a bounded
context may have a store of its own.

**Domain at the center, adapters at the edge.** The architecture is hexagonal. Entities,
aggregates and value objects hold the business rules; Features use them through repository and
service ports; adapters (SQLAlchemy, Redis, S3, a broker, a partner API) sit behind those ports
and are chosen in the composition root. The domain never imports an adapter.

**One operation, many wires.** Gateways publish the operations a deployment chooses over REST
with OpenAPI 3.1, JSON-RPC 2.0, gRPC, MCP and message queues, each derived from the same
registration. Adding a wire never changes the use case, and every wire answers failures with the
same classification.

**Local equals remote.** A bounded context runs in the process that composes it or on another
host, and the caller writes the same call in both cases. The answer is the declared DTO and a
domain error arrives as its own class. A service starts as a modular monolith and moves a context
out through configuration once the boundary is proven.

**Facts are data.** Domain events are recorded by the aggregate, stored with it in the same
transaction and published after commit, so a committed fact is never lost and a consumer
deduplicates by event id.

**Optional integrations.** The core runs with in-memory stores and `SyncQueue`. SQLAlchemy,
FastAPI, gRPC, MCP, brokers, OpenTelemetry and cloud adapters are extras a project installs when
it composes them.

```mermaid
flowchart LR
    subgraph Wires["Entrypoints"]
        REST["REST · OpenAPI"]
        RPC["JSON-RPC"]
        GRPC["gRPC"]
        MCP["MCP tools"]
        Q["Queue"]
        Cron["Cron · workers"]
    end
    subgraph Context["Bounded context · UseFramework"]
        Bus["Bus: context, access, interceptors"] --> Case["Feature or ApplicationService"]
        Case --> Model["Domain model"]
        Case --> Repo["Repository port"]
        Case --> Comp["Application components"]
    end
    Wires --> Bus
    Repo --> DB["Database adapter"]
    Comp --> Providers["Stores, brokers, providers"]
    Case -- "same call" --> Remote["Another context, here or on another host"]
```

Read the arrows as runtime calls, not as package imports. The composition root supplies every
adapter and chooses which operations each entrypoint publishes.

### What is at the root, and why

The folders of `sincpro_framework/` are ordered by what depends on what. Each group has one question,
and the first one that is answered with a yes is the place of a new piece.

| Group | Its question | What it holds |
|---|---|---|
| **Core** | Is a use case written with it, or told to another one through it? | the bus and its files, `bus_pipeline`, `context`, `ddd`, `aio`, `interactions`, `event_driven`, `observability`, `settings`, `introspection`, `remote_execution` |
| `common` | Do several packages use it, and does it know none of them? | ids, naming, ordering, failures, serialization, scoping |
| `data_layer` | Does it store data? | `orm`, `store`, `caching`, `migrations`, `object_storage`, `data_analysis`, `repositories` |
| `entrypoints` | Does somebody come in through it? | every wire, workers and crons, `desktop`, `service_client` |
| `infrastructure` | Is it not functional: without it an application does the same, slower, weaker or more exposed? | `rate_limiter`, `circuit_breaker`, `retry`, `http_client`, `transport`, `aws`, `child_process` |
| `plugins` | Does a feature go away without it, and the rest go on working? | `auth`, `tenancy`, `conversations`, `pipelines`, `runtime_use_cases` |
| `test_environment` | Is it only to test? | a whole application under test, and `unit` for one piece at a time |

`common` and `infrastructure` are both used by everybody. What tells them apart is that a piece of
`common` says how something is written — an id, a name, an order —, and one of `infrastructure` how
something runs. `tests/core/test_package_direction.py` holds the list of the root and the files that
know a plugin, and that second list only shrinks.

<a id="what-a-module-exports"></a>

### What a module exports

A module built in layers exports its **domain** and its **entrypoints**: the ports and the values a
project writes with, and what it calls. Its services, its adapters and its infrastructure are how it
does its work, and are on no door.

```python
from sincpro_framework.data_layer.store import KeyValueStore, Leases
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
```

An adapter is a choice, made once where a service is composed, so it is imported from its own file:
the line says which one was chosen and which extra it needs. [Public names](public-names.md) has every
name with the place it is imported from, and `tests/core/test_module_doors.py` keeps the doors so.

### The architectural stance

| Decision | What it means in a service | Industry anchor |
|---|---|---|
| A bounded context is a bus | Each context registers its own operations, dependencies and stores | [Bounded Context](https://martinfowler.com/bliki/BoundedContext.html) (Evans) |
| Hexagonal layers | Domain and use cases never import adapters; the composition root wires them | [Hexagonal Architecture](https://alistair.cockburn.us/hexagonal-architecture/) (Cockburn) |
| The use case owns the transaction | A Feature's repository unit of work decides what commits together | [Unit of Work](https://martinfowler.com/eaaCatalog/unitOfWork.html), [Service Layer](https://martinfowler.com/eaaCatalog/serviceLayer.html) (Fowler) |
| Events stored with the aggregate | The fact commits with the change and is published after commit | [Transactional Outbox](https://microservices.io/patterns/data/transactional-outbox.html) |
| One operation, many wires | A wire is a gateway over the catalog, never a second implementation | [OpenAPI 3.1](https://spec.openapis.org/oas/v3.1.0), [JSON-RPC 2.0](https://www.jsonrpc.org/specification), [MCP](https://modelcontextprotocol.io/specification) |
| Local equals remote | Where a context runs is configuration; the call does not change | [MonolithFirst](https://martinfowler.com/bliki/MonolithFirst.html) (Fowler) |
| Context travels with the call | Tenant, user and correlation follow nested calls, threads, queues and hosts | [W3C Trace Context](https://www.w3.org/TR/trace-context/), [OpenTelemetry propagation](https://opentelemetry.io/docs/concepts/context-propagation/) |

The [bibliography](core/references.md#bibliography) lists every source the documentation cites.

## The three sections

| Section | Its question | Start here |
|---|---|---|
| **Core** | Who owns a rule, and what happens when a typed operation executes? | [Core](core/README.md) |
| **Application components** | What stateful or reusable behavior can a service compose? | [Application components](application_components/README.md) |
| **Entrypoints** | How does an operation become an HTTP call, a tool, a message or scheduled work, and where does it run? | [Entrypoints](entrypoints/README.md) |

Persistence lives under Core because repository contracts, the domain model and Criteria are the
common vocabulary every application component uses. SQLAlchemy and external stores are
implementations selected at composition time.

## Start from the work you own

| Reader | First task | What you can verify afterwards |
|---|---|---|
| New framework user | [Build your first service](entrypoints/first-service.md) | One price lookup runs through Python and HTTP, and its route appears in OpenAPI. |
| Domain engineer | [Implement the billing repository](core/persistence/guide.md) and trace [execution](core/execution.md) | The operation that owns a business decision and the transaction that saves it. |
| Client or agent integrator | [Export the deployed contract](entrypoints/contracts.md#export) or [publish MCP tools](entrypoints/mcp.md) | The operation identity, input and binding the chosen gateway exposes. |
| Service designer | [Choose how work continues](application_components/README.md#choose-how-work-continues) and [select its store](core/context.md#store-selection) | Who owns the state, how long it lives and what a second replica reads. |
| Deployment engineer | [Deploy a service](entrypoints/deployment.md) and [verify the composition](application_components/operate.md) | Where each operation runs, which release is live, and which dependency a failing probe exercises. |
| Framework maintainer | [Maintain the documentation](core/documentation.md) | The changed promise, its owning page, its test and the readers affected. |

## Read a service from its composition root

1. Find the `UseFramework` instances and their dependency registrations. The composition names
   the repositories, adapters and optional application components in use.
2. Find the input DTO and its registered Feature or ApplicationService. The domain operation
   holds the invariant; the use case holds its transaction and access checks.
3. Run `python -m sincpro_framework.entrypoints map module:targets` against the exported gateways.
   It prints every published operation and where it runs, the events each context hears and the
   process listeners ([read the composed service](entrypoints/deployment.md#map-the-service)).
4. For a stateful operation, locate its store and its failure contract. Business rows, context
   state, draft versions and broker deliveries live in different systems.

<a id="every-page"></a>

## Every page and the question it answers

### Core

| Page | The question it answers |
|---|---|
| [Core](core/README.md) | Where does each part of one business decision belong? |
| [Application architecture](core/application-architecture.md) | DDD and hexagonal the Sincpro way: which layer holds what, which way dependencies point, where a new file goes, what may cross a bounded context, and where processes and databases go |
| [Domain model](core/domain.md) | Which rules belong to entities, aggregates and value objects? |
| [Language and messages](core/language.md) | How do locale, translated text and language-dependent values stay separate? |
| [Money and currency](core/money.md) | Where do rounding, splitting and conversion happen? |
| [Tenant-dependent domain values](core/by-tenant.md) | How does one record hold a value that differs per tenant? |
| [References](core/references.md) | How is a record of another context named, and which industry sources do the docs rely on? |
| [Features and ApplicationServices](core/features.md) | How is a use case declared, registered and given its dependencies? |
| [Execution lifecycle](core/execution.md) | What happens, step by step, when a DTO is dispatched? |
| [Async callers](core/async.md) | How does an async host call synchronous handlers without blocking its loop? |
| [Execution context](core/context.md) | Why do the tenant, the user and the trace live in a context, and how is it opened, read, stored and carried? |
| [Composition and extension](core/composition.md) | How are dependencies bound, replaced and extended? |
| [Interceptors](core/interceptors.md) | How does a policy run around many handlers, and in what order? |
| [Execution signals](core/signals.md) | How does the framework announce that an execution started, completed or failed? |
| [Failures and error handlers](core/failures.md) | How is a failure classified, handled and answered on every wire? |
| [Settings](core/settings.md) | How is configuration declared, sourced and resolved into typed shapes? |
| [Introspection](core/introspection.md) | What does a bounded context say of itself, and how is a use case tied to an entity? |
| [Maintain the documentation](core/documentation.md) | Where does a specification live and what must a component page contain? |
| [Persistence](core/persistence/README.md) | How does domain state map to storage and typed queries? |
| [Build a billing repository](core/persistence/guide.md) | What does a complete repository look like, end to end? |
| [Active Record](core/persistence/active-record.md) | How can an aggregate name and reuse a query through its context's repository? |
| [Criteria and query semantics](core/persistence/criteria.md) | How does a caller ask a repository for records? |
| [Transactions, concurrency and recovery](core/persistence/transactions.md) | What commits together, and how are stale writes and contention handled? |
| [Row scope, fields and archive lifecycle](core/persistence/access.md) | Which rows and fields may an identity read and write? |
| [Repository hooks](core/persistence/hooks.md) | How does a rule that asks something outside run each time a record is read, saved or removed? |
| [Rules of an entity](core/persistence/rules.md) | How does an entity say what is computed from its fields, and what has to be true of them? |
| [Migrate persistent stores](core/persistence/migrations.md) | How are schema changes declared per context and run in order? |
| [Extend an entity across modules](core/persistence/extensions.md) | How does another module add fields to an entity it does not own? |

### Application components

| Page | The question it answers |
|---|---|
| [Application components](application_components/README.md) | Which reusable behavior fits the work, and how does it continue across calls? |
| [Record operations](application_components/records.md) | How does a model get read, edit and import operations without writing each one? |
| [Drafts](application_components/drafts.md) | Where do unfinished form values live between calls? |
| [Preview a command](application_components/dry-run.md) | How does a caller see a command's effects before committing it? |
| [Interactions](application_components/interactions.md) | How do clients drive shared, versioned state across several calls? |
| [Pipelines](application_components/pipelines.md) | How does the server run, resume and retry an ordered sequence of steps? |
| [Domain events and delivery](application_components/events.md) | How is a committed fact recorded and delivered exactly as often as needed? |
| [Publish over a broker](application_components/brokers.md) | How do the events of a service reach another through Kafka, RabbitMQ, Redis or NATS? |
| [Record conversations](application_components/conversations.md) | How are messages and activity attached to a business record? |
| [Authentication and authorization](application_components/identity/README.md) | Who is calling, and may they run this operation? |
| [Authentication](application_components/identity/authentication.md) | Who is calling, by what they brought: a token, a key, a signature? |
| [Authorization server](application_components/identity/authorization-server.md) | How does an application of somebody else act for one of my users? |
| [Credentials for the calls a service makes](application_components/identity/oauth-client.md) | Which token does the service present when it calls out, and who renews it? |
| [Roles and permissions](application_components/identity/grants.md) | Who holds which role in each company, and who may change it? |
| [Accounts of the service](application_components/identity/accounts.md) | How does a service have users of its own, with a password? |
| [How callers stay signed in, and in which company they work](application_components/identity/choosing.md) | How soon does a token stop working, and who says the company? |
| [Sessions](application_components/identity/sessions.md) | How does a sign-in last while it is used, and end at once? |
| [Tenancy](application_components/identity/tenancy.md) | Which tenant operates in a call, and how are records scoped to it? |
| [Cache](application_components/reliability/cache.md) | How is an answer reused, and what lets go of it when the data changes? |
| [Idempotency](application_components/reliability/idempotency.md) | How does a write that is sent twice run once? |
| [Call another service over HTTP](application_components/reliability/http-client.md) | What does a failed call mean, and when is it sent again? |
| [Circuit breakers](application_components/reliability/circuit-breaker.md) | When does the service stop calling a failing dependency? |
| [Rate limiting](application_components/reliability/rate-limits.md) | How are inbound requests bounded and outbound calls paced? |
| [Leases](application_components/reliability/leases.md) | How does one owner hold a key across replicas for a bounded time? |
| [Observability](application_components/observability.md) | How is work found and followed across traces, logs, errors and metrics? |
| [Measure a use case, and describe each run](application_components/metrics.md) | How does a use case count what the business asks, and which values go on its trace instead? |
| [Analyse and export what a query answers](application_components/analytics.md) | How is a query read once, handed to pandas, polars or DuckDB, and written whole to a file? |
| [Files](application_components/object-storage.md) | Where do the bytes of a file go, and who opens its link, how many times and until when? |
| [AWS adapters](application_components/aws.md) | Which AWS services back which framework ports? |
| [Load use cases while the service runs](application_components/runtime-use-cases.md) | How does a use case stored in a table answer, with no release? |
| [Bounded-context registry](application_components/registry.md) | How does a composition root collect and discover its contexts? |
| [Verify a composed service](application_components/operate.md) | How is a composition proven before release? |
| [Test environment](application_components/test-environment.md) | How does a test drive the real application, in this process, across replicas, or from TypeScript? |
| [Architecture map](application_components/architecture-map.md) | How is each context built, how do the contexts meet, and how many patterns answer each design question? |

### Entrypoints

| Page | The question it answers |
|---|---|
| [Entrypoints](entrypoints/README.md) | Which wire fits the caller, and what does a gateway own? |
| [Build a service from one use case](entrypoints/first-service.md) | What is the smallest runnable service over HTTP? |
| [REST](entrypoints/rest.md) | How are operations published as REST routes with OpenAPI? |
| [REST resources](entrypoints/resources.md) | How does a family of operations bind to one REST resource? |
| [JSON-RPC](entrypoints/rpc.md) | How are operations published as JSON-RPC methods with OpenRPC? |
| [gRPC](entrypoints/grpc.md) | How are operations published as gRPC methods with reflection and health? |
| [MCP](entrypoints/mcp.md) | How are operations published as tools an AI agent discovers and calls? |
| [Queue entrypoint](entrypoints/queue.md) | How does a broker message become an execution, and how is it settled? |
| [Cron](entrypoints/cron.md) | How does a schedule invoke an operation, and which replica runs a tick? |
| [Workers](entrypoints/workers.md) | How are long-lived loops started and stopped? |
| [Public catalogs and generated clients](entrypoints/contracts.md) | What contract does a deployment publish, and how is a client generated from it? |
| [A Python client of a service](entrypoints/python-client.md) | How does a test, a script or another service call an API with typed Commands? |
| [Live changes](entrypoints/changes.md) | How does a client learn that a view it read is stale? |
| [Remote bounded contexts](entrypoints/remote-contexts.md) | How does a context run on another host with the same call? |
| [Liveness and readiness](entrypoints/readiness.md) | Should the orchestrator restart the process or withdraw traffic? |
| [Deploy a service](entrypoints/deployment.md) | Where does each context run, how is the release named, and how is the surface laid out? |
| [Desktop](entrypoints/desktop.md) | How is the application installed, opened, updated and repaired on the customer's machine? |
| [A transport of your own](entrypoints/custom-transport.md) | How does a transport the framework does not have publish the use cases? |

## Conventions

Every page is in English and describes the framework at this revision; the specification for an
installed release is the page at that release's tag. The documentation tests execute the `python`
blocks of every registered page. Changes to a capability update its owning page in the same pull
request; [maintain the documentation](core/documentation.md) defines the page template, stable
anchors and review steps.
