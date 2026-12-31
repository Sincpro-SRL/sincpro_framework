# 🚀 Sincpro Framework

**The application layer for enterprise Python services.** Write a use case once — typed,
validated, secured, traced and transactional — and serve it to Python, REST, JSON-RPC, gRPC,
AI agents, queues and schedules without touching it again.

![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)
![Version 3.53](https://img.shields.io/badge/version-3.53-informational)
![License MIT](https://img.shields.io/badge/license-MIT-green)
![Architecture](https://img.shields.io/badge/architecture-hexagonal%20%C2%B7%20DDD-purple)

Sincpro Framework puts the application layer of each bounded context behind one object, a
`BoundedContext`. A developer hands it a typed `DataTransferObject` (DTO); its bus runs the use case
with its dependencies, its permissions, its transaction and its telemetry. The same call works from a
test, from another context in the same process, or from another service across the network —
the domain keeps its business rules free of infrastructure, and the infrastructure can change
without rewriting them.

## 💼 Why Sincpro Framework

| You need… | Sincpro gives you… |
|---|---|
| **One codebase, every channel** | A use case is published as REST + OpenAPI, JSON-RPC, gRPC, MCP tools for AI agents, a queue consumer or a cron — from the same declaration |
| **Security an auditor signs off** | Permissions per use case, row and field rules on every read and write, OAuth/JWT/API keys/mTLS, and multi-tenancy (pool, silo or bridge) enforced as a data filter |
| **Data that scales** | A typed ORM over SQLAlchemy with one query language (`Criteria`), cursor pagination, aggregation, pivots, exports, optimistic locking and an opt-in Active Record |
| **Production from day one** | OpenTelemetry traces, Sentry/GlitchTip errors and Prometheus metrics with nothing to call; idempotency, rate limits, circuit breakers and leases across replicas |
| **Growth without rewrites** | Bounded contexts that move to another service without changing their callers, entity extensions across modules, use cases loaded at runtime, migrations on one timeline |
| **Teams and AI that build it right** | [One architecture](#-architecture-ddd-and-hexagonal-the-sincpro-way) and vocabulary for every service, typed end to end, [living specifications](#-documentation-living-specifications) whose examples run in CI, and skills that teach coding agents the framework |

**Built for** ERPs and back offices, multi-tenant SaaS, billing and fiscal systems, payment and
integration platforms — services where correctness, traceability and evolution matter more than
the first demo.

## ⚡ Quick Start

Install the base package to run the example:

```bash
pip install sincpro-framework
```

### 🏁 Quick Example

A payments service charges a card. This is its whole application layer, in one file:

```python
from decimal import Decimal

from sincpro_framework import DataTransferObject, Feature, BoundedContext

# 1. The "payments" bounded context: the only door to its use cases
payments = BoundedContext("payments")


# 2. An adapter: how a card gets charged. A real one calls CyberSource, Stripe or a bank.
class CardProcessor:
    def charge(self, card_token: str, amount: Decimal) -> str:
        return f"txn-{card_token}-{amount}"


payments.add_dependency("processor", CardProcessor())  # every Feature reads it as self.processor


# 3. A use case: what is asked, what is answered, and the Feature that answers it
class CommandChargeCard(DataTransferObject):
    card_token: str
    amount: Decimal


class ResponseChargeCard(DataTransferObject):
    transaction_id: str


@payments.feature(CommandChargeCard)
class ChargeCard(Feature):
    def execute(self, dto: CommandChargeCard) -> ResponseChargeCard:
        transaction_id = self.processor.charge(dto.card_token, dto.amount)
        return ResponseChargeCard(transaction_id=transaction_id)


# 4. Any caller — a script, a test, a REST route, an AI agent — executes the same command
result = payments(CommandChargeCard(card_token="tok_visa", amount=Decimal("120.50")), ResponseChargeCard)
print(result.transaction_id)  # txn-tok_visa-120.50
```

What came with it, without writing it:

- **Validation** — `CommandChargeCard(amount="abc")` is refused before the Feature runs.
- **Injection** — the Feature never builds its processor; a test swaps it in one line.
- **Telemetry** — the call is logged with its `trace_id`, and becomes a span and an error report
  as soon as an exporter is configured.
- **One door** — the same command can be published as REST, JSON-RPC, gRPC, an MCP tool or a
  queue consumer by an [entrypoint](docs/entrypoints/README.md), without touching `ChargeCard`.

In a real service each numbered step is its own file. [A service, file by file](#-a-service-file-by-file)
shows the same payments context laid out the way every Sincpro service is.

## 🧰 Everything in the box

Each capability is optional and composes with the rest: adopt the bus today, the ORM tomorrow,
an entrypoint when the service needs one.

| Area | What you get | Specification |
|---|---|---|
| **Architecture** | DDD and hexagonal as one layering every service shares: layers, dependency direction, bounded-context boundaries, checked in a test | [Application architecture](docs/core/application-architecture.md) · [Domain model](docs/core/domain.md) |
| **Use cases** | `Feature` (one use case) and `ApplicationService` (orchestration) on a typed bus; Pydantic DTOs; dependency injection; sync handlers with async callers and free-threading | [Features and ApplicationServices](docs/core/features.md) · [Async callers](docs/core/async.md) |
| **Context** | The memory of what is running: who is calling, for which tenant, in which language, read from anywhere and carried to threads and other services. And the store of the runtime: cache, drafts, sessions, leases and the rest, all in one place with one line | [Execution context](docs/core/context.md) |
| **Interceptors** | Code around one or every use case — audit, credit checks, feature flags, retries — and explicit replacement of a core handler | [Interceptors](docs/core/interceptors.md) · [Composition and extension](docs/core/composition.md) |
| **Failures** | Error handlers per feature, application service and bus; domain, client and programming errors named for who must act | [Failures and error handlers](docs/core/failures.md) |
| **Domain model** | Entities, value objects, relations, money and currency, tenant-dependent values, a compiled metamodel | [Domain model](docs/core/domain.md) · [Money](docs/core/money.md) |
| **Persistence** | Repositories over SQLAlchemy or memory, `Criteria`, units of work, locks, hooks, rules, extensions, event sourcing, Active Record | [Persistence](docs/core/persistence/README.md) · [Active Record](docs/core/persistence/active-record.md) |
| **Records out of the box** | `Get`, `Search`, `LiteralSearch`, `Export`, forms with drafts, command previews, imports — from the model alone | [Record operations](docs/application_components/records.md) · [Drafts](docs/application_components/drafts.md) · [Previews](docs/application_components/dry-run.md) |
| **Identity and access** | Inbound authentication, an OAuth server, outbound credentials, roles and grants, record and field rules, rules scoped to a use case | [Authentication and authorization](docs/application_components/identity/README.md) · [Row and field rules](docs/core/persistence/access.md) |
| **Multi-tenancy** | Tenant resolution, memberships, isolation on every read and write, per-tenant settings, numbering, migrations and crons | [Tenancy](docs/application_components/identity/tenancy.md) |
| **Events** | Domain events recorded with the change, published on commit, delivered in order over Kafka, RabbitMQ, Redis or NATS | [Domain events](docs/application_components/events.md) · [Brokers](docs/application_components/brokers.md) |
| **Long-running work** | Pipelines of steps with retries and approvals, interactions with versioned state, record conversations, live changes | [Pipelines](docs/application_components/pipelines.md) · [Interactions](docs/application_components/interactions.md) · [Conversations](docs/application_components/conversations.md) |
| **Reliability** | An HTTP client that retries only what may be repeated, query caching with invalidation on commit, idempotency, rate limits, circuit breakers, leases — on memory, Redis/Valkey, Memcached or DynamoDB | [Cache](docs/application_components/reliability/cache.md) · [Idempotency](docs/application_components/reliability/idempotency.md) · [Circuit breakers](docs/application_components/reliability/circuit-breaker.md) · [HTTP client](docs/application_components/reliability/http-client.md) |
| **Entrypoints** | REST, JSON-RPC, gRPC, MCP, queues, crons, workers; published contracts and generated clients | [Entrypoints](docs/entrypoints/README.md) · [Contracts](docs/entrypoints/contracts.md) |
| **Distribution** | Bounded contexts hosted by other services and called as if local, over gRPC or HTTP | [Remote bounded contexts](docs/entrypoints/remote-contexts.md) |
| **Operations** | Migrations across contexts and stores, readiness, deployment, verification of a composed service | [Migrations](docs/core/persistence/migrations.md) · [Deploy a service](docs/entrypoints/deployment.md) · [Verify a service](docs/application_components/operate.md) |
| **Data and files** | Analysis with pandas, polars or DuckDB over Arrow; object storage; AWS adapters | [Analyse and export](docs/application_components/analytics.md) · [Object storage](docs/application_components/object-storage.md) |
| **Observability** | Traces, errors and metrics per use case, by default | [Observability](docs/application_components/observability.md) · [Metrics](docs/application_components/metrics.md) |
| **Settings** | Typed settings per bounded context from YAML and the environment | [Settings](docs/core/settings.md) |

### Compared with wiring it yourself

| Concern | By hand in each service | With Sincpro Framework |
|---|---|---|
| A new channel (REST, gRPC, MCP, queue) | A controller per operation, validation and errors again | A gateway publishes the bus; the use case does not change |
| Permissions and tenant isolation | A check in every handler, a `WHERE` in every query | Declared once; applied to every read, write, export and cache entry |
| Traces, errors and metrics | Instrumentation per endpoint | Every use case, by default |
| Moving a module to its own service | Rewrite its callers as HTTP clients | Change the context map; callers keep calling the bus |
| Onboarding a developer or an AI agent | Each service has its own conventions | One architecture, one vocabulary, published skills |

## 🤖 Skills for AI coding agents

This repository is a Claude Code plugin marketplace. The `sincpro-framework` plugin carries a
router skill — the framework's vocabulary, architecture and the mistakes to avoid — and one skill
per component: core, context, persistence, criteria, domain events, caching, auth, tenancy,
extensions, observability, settings, entrypoints, operations and analytics. An agent working in
any service that uses the framework reads them before writing code.

Install once per machine (needs read access to this repository through your git credentials):

```bash
claude plugin marketplace add Sincpro-SRL/sincpro_framework
claude plugin install sincpro-framework@sincpro
```

Pull the skills of the latest commit:

```bash
claude plugin marketplace update sincpro
claude plugin update sincpro-framework@sincpro
```

From a clone of this repository, use `make skills-install` and `make skills-update`.
The `make skills-validate` target checks the local marketplace. Inside a Claude Code session the equivalents are
`/plugin marketplace add Sincpro-SRL/sincpro_framework` and
`/plugin install sincpro-framework@sincpro`.

To give every collaborator of a service the skills with no command, commit this to that
service's `.claude/settings.json`; Claude Code offers to install it when the folder is trusted:

```json
{
  "extraKnownMarketplaces": {
    "sincpro": {
      "source": { "source": "github", "repo": "Sincpro-SRL/sincpro_framework" }
    }
  },
  "enabledPlugins": { "sincpro-framework@sincpro": true }
}
```

The plugin has no `version`: each commit is a version, so an update always brings the skills
that match the code on `main`. Agents other than Claude Code reach the same guidance through
Sincpro's knowledge MCP server.

### Updating existing services

The skills and the Python package are installed separately. When updating a consumer such as
Forge or MCP Odoo, check its installed framework version and update the skills as well. Use the
reference for the matching release to review changes to persistence, event history and delivery.
[Persistence](docs/core/persistence/README.md) · [Domain events and delivery](docs/application_components/events.md)

## 🔖 Versions

The framework follows [Semantic Versioning](https://semver.org): a change that breaks a project that already
works comes only in a major version.

| The version that goes up | What it brings | What a project does |
|---|---|---|
| Major, `5.4.2` → `6.0.0` | Something breaks | Changes what the release's note says, name by name |
| Minor, `5.4.2` → `5.5.0` | Something new | Nothing: it updates |
| Patch, `5.4.2` → `5.4.3` | A fix | Nothing: it updates |

So a service asks for `sincpro-framework = "^5.0"` and takes every minor and every patch.

**What counts**: every [public name](docs/public-names.md), with what it takes and what it answers; and what travels or
is saved — an API's documents, an event, a key of the store, a table of the migrations. A name that is not on that page
may change with any version.

**A pull request that breaks one** is titled `major(#ticket)!: what changes` and carries the label `major`, which is what
raises the number. A test holds the page of public names: a name does not disappear in silence.

## 📑 Table of Contents

[Why Sincpro Framework](#-why-sincpro-framework) · [Everything in the box](#-everything-in-the-box) · [Compared with wiring it yourself](#compared-with-wiring-it-yourself) · [Versions](#-versions)

1. [Architecture: DDD and hexagonal, the Sincpro way](#-architecture-ddd-and-hexagonal-the-sincpro-way)
    - [The layers of a bounded context](#-the-layers-of-a-bounded-context)
    - [Why Use a Unified Bus Pattern?](#-why-use-a-unified-bus-pattern)
2. [Key Features of the Sincpro Framework](#-key-features-of-the-sincpro-framework)
    - [DTO Validation with Pydantic](#-dto-validation-with-pydantic)
    - [Dependency Injection](#-dependency-injection)
    - [Inversion of Control (IoC)](#-inversion-of-control-ioc)
    - [The Context: the Memory of What Is Running](#-the-context-the-memory-of-what-is-running)
    - [Interceptors](#interceptors)
    - [Error Handling at Different Levels](#-error-handling-at-different-levels)
    - [Bus Pattern for Component Communication](#-bus-pattern-for-component-communication)
    - [Decoupled Logic Execution](#-decoupled-logic-execution)
    - [Application Service Orchestration](#-application-service-orchestration)
    - [Jobs of steps, one at a time across replicas](#jobs-of-steps-one-at-a-time-across-replicas)
    - [Reads and forms of one aggregate, built in](#-reads-and-forms-of-one-aggregate-built-in)
    - [Interactions, conversations and live changes](#interactions-conversations-and-live-changes)
    - [Reliability and object storage](#reliability-and-object-storage)
    - [IDE Support with Typing](#-ide-support-with-typing)
    - [Caching](#caching)
    - [Authorization](#authorization)
    - [Multi-tenancy](#multi-tenancy)
    - [Crons](#crons)
    - [Registry of one process](#registry-of-one-process)
    - [One process, the loops it runs](#one-process-the-loops-it-runs)
    - [Migrations](#migrations)
    - [Data analysis](#data-analysis)
    - [Runtime use cases](#runtime-use-cases)
    - [Persistence and the ORM](#persistence-and-the-orm)
3. [Features vs. Application Service](#-features-vs-application-service)
4. [A service, file by file](#-a-service-file-by-file)
    - [adapters/cybersource.py](#adapterscybersourcepy--how-things-get-done)
    - [domain/charge.py](#domainchargepy--the-rule-on-the-type-it-constrains)
    - [infrastructure/dependencies.py](#infrastructuredependenciespy--adapter-registration)
    - [infrastructure/framework.py](#infrastructureframeworkpy--the-typed-bases-of-the-context)
    - [\_\_init\_\_.py — Bootstrap the Bounded Context](#__init__py--bootstrap-the-bounded-context)
    - [services/tokenize_card.py — a Feature](#servicestokenize_cardpy--a-feature-one-use-case-one-file)
    - [services/pay_with_card.py — an ApplicationService](#servicespay_with_cardpy--an-applicationservice-use-cases-that-succeed-together)
    - [Executing a use case](#executing-a-use-case--the-same-call-from-every-caller)
    - [Testing Dependency Consistency](#testing-dependency-consistency)
    - [Testing Real Flows — One Service, Several, or a Web](#testing-real-flows--one-service-several-or-a-web)
    - [Handler Lifetime — one instance serves every execution](#handler-lifetime--one-instance-serves-every-execution)
    - [Swapping a Dependency in a Test](#swapping-a-dependency-in-a-test)
    - [Asserting What a Use Case Published](#asserting-what-a-use-case-published)
    - [Checking Imports and Layers](#checking-imports-and-layers)
5. [Error Handling](#-error-handling)
6. [Persistence (ORM)](#persistence-orm) — aggregates, repository, queries, hooks, events
    - [What it covers](#what-it-covers)
    - [How to, by topic](#how-to-by-topic)
    - [Active Record](#active-record)
7. [Crons](#crons-1) — a registry per bounded context, a background process, one run per tick
8. [Migrations](#migrations-1) — every context and store on one timeline, one command
9. [Data analysis](#data-analysis-1) — a query read once, merged page by page, handed to pandas, polars or DuckDB
10. [Runtime use cases](#runtime-use-cases-1) — use cases stored as source, loaded onto the bus without a deploy
11. [Documentation: living specifications](#-documentation-living-specifications)
12. [Entrypoints](#entrypoints)
    - [REST](docs/entrypoints/rest.md) and [REST resources](docs/entrypoints/resources.md)
    - [Public contracts and generated clients](docs/entrypoints/contracts.md)
    - [Queue entrypoint](docs/entrypoints/queue.md)
    - [MCP tools](docs/entrypoints/mcp.md)
    - [JSON-RPC](docs/entrypoints/rpc.md)
    - [gRPC](docs/entrypoints/grpc.md)
    - [Bounded contexts across services](#bounded-contexts-across-services)
13. [Observability](#observability) — tracing (OTLP) + errors (Sentry/GlitchTip)
14. [Configuration or settings](#configuration-or-settings)
15. [Variables](#-variables)
16. [Tests & coverage](#-tests--coverage)
17. [Python 3.14 & Free-Threading Notes](#-python-314--free-threading-notes)

## 🧭 Architecture: DDD and hexagonal, the Sincpro way

Sincpro Framework is the **application layer** of a service built with Domain-Driven Design and
hexagonal architecture ([Ports and Adapters](https://alistair.cockburn.us/hexagonal-architecture/)).
It is not textbook DDD: it is a pragmatic naming and layering system in which **folder names
express intent**, so anyone — a developer or an AI agent — opens any Sincpro service and knows
where things live and why. Three principles decide every case:

1. **Semantics over convention.** `domain/` says more than `models/`; `charge_card.py` says more
   than `service.py`.
2. **Grow by evidence, not by anticipation.** No folder, interface or abstraction until there is
   a concrete reason: several files, several implementations, several consumers.
3. **Separate by vocabulary.** Business logic versus software-engineering concerns is the first
   split, not internal versus external.

### 🏗️ The layers of a bounded context

| Layer | Holds | Depends on |
|---|---|---|
| `domain/` | **What things are**: aggregates, value objects, rules on the type they constrain, ports the use cases call | Nothing outside the domain |
| `services/` | **The application layer**: one file per use case — its Command, its Response, its `Feature` or `ApplicationService` | `domain/`, the context's bus, other services' DTOs only |
| `adapters/` | **How things get done**: one module per external system or replaceable mechanism, one facade each | `domain/`; never another adapter |
| `infrastructure/` | **Wiring**: the bus, `dependencies.py` — the only file that chooses adapters — tables, logger | Everything inside the context |
| `entrypoints/` | **Transport**: gateways that publish the buses over REST, RPC, gRPC, MCP, queues | The buses and their DTOs; nothing imports it |

```text
 HTTP · MCP · RPC · gRPC · queue · cron · test · another context
                          │  Command DTO
                          ▼
   entrypoints/  ──►  the bus of the context  ──►  services/  (Feature · ApplicationService)
                                                     │                │
                                                     ▼                ▼
                                                 domain/    ◄──   adapters/  ──►  database · processor · other services
                                       (rules, ports)      implement the ports
```

**Where a file goes** — ask in order, stop at the first yes:

1. Pure vocabulary or a rule, no I/O? → `domain/`, as a method of the type it constrains.
2. I/O, or a mechanism whose replacement changes results? → an adapter, registered in `dependencies.py`.
3. One atomic operation? → a `Feature`.
4. Several use cases that succeed or fail together? → an `ApplicationService` over `self.feature_bus`.
5. A new vocabulary with its own lifecycle? → a new bounded context, with its own bus.
6. A new way to reach existing use cases? → an exposure decorator and a gateway, never a new use case.

**Boundaries that hold as the service grows:**

- **Ports only when they earn it** — two implementations, or a test double that is a real
  consumer — and they live with whoever calls them.
- **Contexts form a layered, acyclic graph.** A context reaches a lower one's use cases through
  its bus, injected as a dependency, never by importing its services or adapters.
- **The extraction test:** could this context be lifted into its own service, taking only the
  layers below it? If not, the boundary is decoration.
- **`common/` is for the genuinely universal** — used by two contexts, meaning the same thing,
  changing together. Two customers with overlapping fields and different rules are two models:
  duplicating them is correct, not debt.

`layer_violations("my_service")` checks these import rules in a test. The full specification —
the replaceability test, facades, the three repository layouts, the bootstrap order and a
runnable two-context example — is [Application architecture](docs/core/application-architecture.md);
aggregates, value objects and rules are the [Domain model](docs/core/domain.md).

### 🤔 Why Use a Unified Bus Pattern?

The Sincpro Framework adopts a **unified bus pattern** as a single point of entry for managing use cases, dependencies,
and services within a bounded context. This simplifies the architecture by encapsulating all requirements of a given
context, ensuring a clear and consistent structure.

Using a unified bus lets developers use the dependencies registered for a context without
initializing adapters in each handler. A caller depends on the context's bus and DTO contract.
The same call can execute in the current process or reach a context hosted by another service,
so the composition can change as the application grows. [Application architecture](docs/core/application-architecture.md)

## 🔑 Key Features of the Sincpro Framework

The Sincpro Framework follows hexagonal architecture principles, promoting modularity, scalability, and development
efficiency. Here are its core features:

### ✅ DTO Validation with Pydantic

- Utilizes **Pydantic** to validate Data Transfer Objects (DTOs).
- Ensures only well-structured data is allowed into core business logic, reducing errors and maintaining data integrity.

### 🧩 Dependency Injection

- Facilitates integration of user-defined dependencies, promoting modular design.
- Enhances unit testing by allowing easy mocking or replacement of dependencies.

### 🔄 Inversion of Control (IoC)

- Automates the instantiation and configuration of components, reducing boilerplate code.
- Encourages loose coupling, making systems more adaptable and maintainable.

### Interceptors

See [docs/core/interceptors.md](docs/core/interceptors.md) for the contract and runnable recipes.

- `@billing.interceptor(CommandX)` runs a function **around** one use case — `@billing.interceptor()`
  around all of them — however it is executed: at the entry, from an ApplicationService, a workflow
  step or a scheduled tick.
- It can veto, adjust the Command (`model_copy`), adjust the response, or answer by itself; it
  never changes their class.
- Recipes: credit check, audit trail, idempotency, cache, retry on a stale write, feature flags,
  timing.
- `@billing.feature(CommandX, replaces=CoreFeature)` has another handler answer **instead** of the
  core's — explicitly: the build log, the span and `introspection.describe()` say who replaced it.

### 📡 The Context: the Memory of What Is Running

It has two halves, and one object reaches both.

- **What is known** of the call: who is calling, for which tenant, in which language, as part of what, and
  whatever a project adds. It is said once, at the entrance. A use case, a hook, a repository or an adapter
  reads it, with nothing passed to it. Two calls at once never see each other's. Every log, span and error
  report says the tenant, the user and the execution, and every metric, the tenant.
- **What is saved**, and outlives the call: the cache, the idempotency records, the drafts, the sessions, the
  interactions, the runs of the pipelines, the notices, the leases, the circuits, the rate limits, what
  access control stores and the publications of files. With nothing said it is the memory of this process.
  One line puts all of it in the store every replica shares, and a bounded context may have one of its own.

```python
from sincpro_framework.context import store_context_in, use_context

# Who is calling, said once
with app.context({"tenant_id": "acme", "user_id": "ana"}):
    app(CommandPay(amount=100), ResponsePay)
    with app.context({"tenant_id": "beta"}):       # a block for another tenant; the user is the same
        app(CommandPay(amount=20), ResponsePay)

# Read by whatever runs below
class Pay(Feature):
    def execute(self, dto: CommandPay) -> ResponsePay:
        tenant = self.context["tenant_id"]         # the same as use_context()["tenant_id"]
        ...

# Where everything that outlives a call is saved, for the whole service
store_context_in(RedisKeyValue(redis))
```

It is a tree: the process, the bounded context, the entrance, each execution, each block. What a block says, or
a use case with `set`, is for what runs inside: whoever called never sees it. `self.context["key"] = value` is
for the whole call, and there they do. The levels, what each component saves and what happens when the store
does not answer are in [Execution context](docs/core/context.md).

#### Propagating context into a `ThreadPoolExecutor`

A thread starts with nothing of who submitted the work: every Feature's `self.context` there is
empty. `ContextExecutor` is a pool that hands each task the submitter's context, and `in_context`
wraps one function for a pool the project already has.

```python
from sincpro_framework.context import ContextExecutor, in_context

class SyncMany(ApplicationService):
    def execute(self, dto: CommandSyncMany) -> ResponseSyncMany:
        with ContextExecutor(max_workers=3) as pool:
            results = list(pool.map(self.feature_bus.execute, dto.items))
        return ResponseSyncMany(results=results)

existing_pool.submit(in_context(self.feature_bus.execute), item)      # a pool of the project's
```

#### Async fan-out with `get_async_bus()`

- A caller that is already `async def` (an async host handler, a script) fans out with
  `framework.get_async_bus()`: get it **once** and await it from as many tasks as wanted — each
  call takes its own copy of the caller's context.
- Each call runs on one of the bus's async threads — the pool REST, JSON-RPC, MCP, a queue and a
  hosted context run on too: the process's, `SINCPRO_FRAMEWORK_ASYNC_THREADS` of them (40 by
  default), or its own with `BoundedContext("sandbox", async_threads=8)`.
  `Feature`/`ApplicationService` stay 100% sync: no "async Feature" variant to maintain.

```python
import asyncio

async def handle_request(billing, dto_a, dto_b, dto_c):
    async_bus = billing.get_async_bus()
    async with asyncio.TaskGroup() as group:
        tasks = [group.create_task(async_bus(dto)) for dto in (dto_a, dto_b, dto_c)]
    return [task.result() for task in tasks]
```

**Cancellation and fan-out reliability**

- Cancelling the awaiting coroutine (an `asyncio.timeout`, a failed `TaskGroup` sibling) drops a
  call still waiting its turn; one already running runs to its end — Python cannot stop a
  thread — with `self.context.cancelled` set, so a use case that works in steps may stop itself.
  Design for that: idempotency, and no assumption that a timeout aborted the work.
- Prefer `asyncio.TaskGroup` (3.11+) over `asyncio.gather`: it cancels its siblings on the first
  failure and raises an `ExceptionGroup`, where `gather` leaves them running.
- The whole picture: [docs/core/async.md](docs/core/async.md).

### ⚠️ Error Handling at Different Levels

- Provides centralized error handling at three independent levels: **global**, **app service**, and **feature**.
- First registered handler executes first. On re-raise, the framework delegates to the next handler in the chain.
- Handlers can be registered **at any point** — before or after the first execution; after, they answer from the next execution. See [docs/core/failures.md](docs/core/failures.md).
- Ensures consistent error management, improving overall reliability.

### 🚌 Bus Pattern for Component Communication

- Implements a bus mechanism to facilitate communication between **Feature** and **ApplicationService** components.
- Decouples component interactions, resulting in more flexible and scalable business logic.

### 🧩 Decoupled Logic Execution

- Supports independent execution of use cases through the **Feature** component, promoting separation of concerns.
- For example, a user registration workflow can be broken down into steps like input validation, profile creation, and
  email notification.

### 🎻 Application Service Orchestration

- Uses a **feature bus** to orchestrate multiple features into complex business workflows (e.g., customer onboarding).
- Integrates smaller use cases into cohesive flows to manage entire business processes effectively.

### Jobs of steps, one at a time across replicas

See [docs/application_components/pipelines.md](docs/application_components/pipelines.md) and [docs/application_components/reliability/leases.md](docs/application_components/reliability/leases.md).

- A `Pipeline` is an ApplicationService that is the order of its steps, declared as data —
  `steps = [CommandCollect, CommandBill]` — with how far each run got kept in the context.
- One line more when it needs it: `retry = Retry()` runs a step again when its failure is worth
  it, `Await("approval")` makes the run wait for a decision, `lease = timedelta(minutes=2)` makes
  it one run of a `run_id` at a time across replicas, and finds the runs whose worker died.
- `Leases` hold a name for one owner at a time on any `KeyValueStore` — renewed in the
  background, `EXPIRED` and not free when its holder stopped renewing, a fence per take.

### 📝 Reads and forms of one aggregate, built in

- `EntityReads` supplies typed operations such as `Get`, `GetMany`, `LiteralSearch`, `Search`,
  `PreviewEntity`, `DomainEvents` and `Export` from the model and the repository.
- `EntityEdits` answers `Edit` throughout a form's life. The caller can keep a draft, reopen it with
  `Get(draft=True)` or list drafts with `Search(drafts=True)`, then save or discard it. Draft
  versions detect edits made from another tab and record versions protect saved data.
- `EntityImports` loads records from files and can match them by a declared identity. A caller
  can also run a command as a preview before committing it.
- The metamodel compiles a model's fields and relationships for discovery. Operations refer to
  that model, so a generated client can use the same field definitions for reads, filters and forms.
  [Record operations](docs/application_components/records.md) · [Drafts](docs/application_components/drafts.md) · [Command previews](docs/application_components/dry-run.md) · [Domain metamodel](docs/core/domain.md#metamodel)

### Interactions, conversations and live changes

An interaction holds scoped, versioned state across a series of client calls. A pipeline is a
sequence the server runs and resumes. For example, clients can join and update a checkout
interaction, while the server runs an approved settlement pipeline independently.
[Interactions](docs/application_components/interactions.md) · [Pipelines](docs/application_components/pipelines.md)

A conversation gives a record or chat a timeline of messages and activity. The application
records changes, and a live stream can tell authorized clients which views to refresh.
[Conversations](docs/application_components/conversations.md) · [Live changes](docs/entrypoints/changes.md)

### Reliability and object storage

Retries of a write can reuse the first answer through idempotency. A rate limiter bounds
incoming traffic or paces calls out, and a circuit breaker pauses calls to a failing dependency.
The composition chooses the stores used to share coordination between replicas.
[Idempotency](docs/application_components/reliability/idempotency.md) · [Cache](docs/application_components/reliability/cache.md) · [Rate limiting](docs/application_components/reliability/rate-limits.md) · [Circuit breakers](docs/application_components/reliability/circuit-breaker.md) · [HTTP client](docs/application_components/reliability/http-client.md)

Object storage keeps file bytes behind a port. The application can create uploads, publish
a URL for object access and clean up expired objects. AWS adapters implement ports for services
such as S3, DynamoDB and SQS. [Object storage](docs/application_components/object-storage.md) · [AWS adapters](docs/application_components/aws.md)

### 💻 IDE Support with Typing

- Uses type hints to enhance code quality and support features like autocompletion and type checking.
- Parameterize it, `BoundedContext[PaymentsDependencyContextType]`. Features get `self.token_adapter`; callers outside a Feature get the same instance as `payments.deps.token_adapter`.

### Events over brokers

See [docs/application_components/brokers.md](docs/application_components/brokers.md).

- The domain keeps `publish(event)` and registering an event on a bus; Kafka, RabbitMQ, Redis
  or NATS carry it through FastStream, behind the `[faststream]` extra.
- `FastStreamQueue(broker).start()` for synchronous code, `aput` for async; `subscribe(broker,
  Subscriber(...))` subscribes every event the buses registered.
- `Publisher(queue, forwarding=True)` returns at once and sends in order on a thread of its own,
  waiting a broker that is down out; `Repository(..., publish_on_commit=publisher)` publishes what
  a write recorded once it committed — [docs/application_components/events.md](docs/application_components/events.md).

### Caching

See [Cache](docs/application_components/reliability/cache.md) and [Idempotency](docs/application_components/reliability/idempotency.md).

- Infrastructure the use case never sees: the composition says which Queries cache their answers —
  `billing.cache.queries(Query, QueryCachePolicy(ttl=…))`.
- An answer is partitioned by tenant unless its policy says `owned_by=()` (reference data), and by
  caller under auth's record or field rules: no caller is served an answer computed for another.
- An answer is tagged by the aggregates the repository noted it read, and invalidated when a commit
  writes one of them; `KeyValueStore` is the provider contract — memory in the core, Redis/Valkey,
  Memcached and DynamoDB as extras — and what contexts, drafts, pipeline runs, cron ticks,
  idempotency and leases share across replicas.

### Authorization

See [Authentication and authorization](docs/application_components/identity/README.md).

- Open by default, decided in the application layer: a use case declares what it requires —
  `@auth.requires(Permission.X)`, `@auth.authenticated` — and the guard, the outermost interceptor
  of the bus, decides before any cache, retry or handler runs.
- Row- and column-level security: `auth.record_rule(Aggregate, condition, granted_by=)` narrows
  every read and write to the records a caller may touch; `auth.field_rule(Aggregate, read=,
  write=)` filters protected fields from answers and refuses unauthorized changes. Use
  `record_rule(..., within=(CommandGenerateDues,))` when a rule applies only during one use case.
  For example, a dues run can read the rows it needs under a rule scoped to that command. Field
  permissions still apply. [Row scope and field rules](docs/core/persistence/access.md)
- One door per job: `auth.server` verifies inbound credentials (JWT from Keycloak, Entra ID or
  Google, introspection, API keys, webhook signatures, mTLS, DPoP) and serves an OAuth
  authorization server; `auth.client` presents outbound ones (client credentials per tenant, token
  exchange); `auth.grants` administers roles at runtime; `auth.accounts` the service's own accounts.

### Multi-tenancy

See [Tenancy](docs/application_components/identity/tenancy.md).

- Opt-in: `tenancy.on(billing)`. The tenant is resolved from the verified token, a header, the
  subdomain or the deployment (`TenantIdentifier`); `Memberships` decides which tenants a caller may
  act in, and a tenant named by a caller who is no member is refused.
- Isolation is a data filter — a global query filter, as EF Core and ABP call it — applied to every
  read and checked on every write, in memory and on SQL: a use case declares it
  (`@tenancy.isolated`), opens it by hand (`self.tenancy.isolated()`), or runs isolated by default
  (`WhenUndeclared.ISOLATE`). The tenant of a stored record is immutable, and a reference to
  another tenant's record is refused at commit.
- Every deployment model: pool (shared tables, a discriminator column), silo (`per_tenant`: a
  database, schema, Odoo instance or bucket per tenant), bridge (pooled and siloed tenants in one
  service), one deployment per customer, and hierarchies (a company and its branches).
- Per tenant: settings, values (`ByTenant[T]`), gapless numbering, migrations, cron runs, cached
  answers and files; lifecycle events (`TenantAdded`, `TenantStatusChanged`); audited support access
  with a reason and an expiry; `describe()` / `find_problems()`; `TenantIsolationContract` tests a
  project's isolation.

### Registry of one process

See [docs/application_components/registry.md](docs/application_components/registry.md).

- `registry.add(billing)` in the context, once the instance exists. An entrypoint imports the
  context packages and then reads `registry.all()` — a gateway, a `Subscriber`, `serve()`.
- The registry is this process's memory, in the order the contexts were added. It does not
  build them and it does not sort them. Another replica builds its own. A context another
  service hosts stays on the context map.

### One process, the loops it runs

See [docs/entrypoints/workers.md](docs/entrypoints/workers.md).

- `Process` stays up and runs each loop (`run` / `stop`) on its own thread until SIGINT,
  SIGTERM, or `stop`. `CronGateway` is a loop. `Poll` calls a function every interval.
- The function is the project's: the Commands that claim a row, a check, a sync. There is no
  job type. A broker stays `faststream run`. A server stays its gateway.

### Crons

See [Crons](#crons-1) for the full section.

- A registry per bounded context (`cron_payments = Crons("cron-payments")`), one `Cron` class per
  cron, the buses it calls injected by their own names — a component beside the buses, not on one.
- By default in a background process: an in-memory orchestrator looks every 5 seconds and gives
  each run a thread of its own; one run per tick across replicas, explicit policies for
  overlapping and missed ticks.

### Migrations

See [Migrations](#migrations-1) for the full section.

- Every context and every store on one timeline: `status` says where the whole system stands,
  `upgrade` and `downgrade --to` move it as one, from a Makefile.
- The core needs no database: `MigrationEngine` is one abstract class for any store; Alembic is
  the engine shipped for SQL, behind the `[migrations]` extra.

### Data analysis

See [Data analysis](#data-analysis-1) for the full section.

- What a `Criteria` answered, held as a `DataFrame` under the repository's fingerprint of the
  read: the next page continues it, asking again reads nothing, a narrower filter is answered
  from a complete read.
- Handed on as Parquet or Arrow to a client, or through the Arrow PyCapsule interface to pandas,
  polars and DuckDB — pyarrow behind the `[data-analysis]` extra.

### Runtime use cases

See [Runtime use cases](#runtime-use-cases-1) for the full section.

- Commands, Responses and a Feature or ApplicationService stored as Python source, loaded onto
  the bus while the service runs; a stored handler may `replaces=` one in code.
- A new generation of the bus is built, checked and swapped in whole; a refused one leaves the
  bus as it was.

### Persistence and the ORM

See [Persistence (ORM)](#persistence-orm) for the full section.

- An aggregate is a plain dataclass; a Feature reads and writes it through `self.repository`.
- One way to ask — `Criteria` — and one shape back — a page with its cursor, count and definition.
- Hooks, domain events, change tracking, event sourcing and publishing on commit on the same repository.

### Observability (tracing + errors)

- **Tracing** (optional): OpenTelemetry spans on every DTO, export via OTLP (`sincpro-framework[opentelemetry]` + `OTEL_EXPORTER_OTLP_ENDPOINT`).
- **Errors** (optional): Sentry/GlitchTip capture on bus exceptions (`sincpro-framework[sentry]` + `SENTRY_PYTHON_DSN` in conf). Isolated client — does not call `sentry_sdk.init()`, does not reuse Odoo's client.
- **Metrics** (optional): every use case timed by bounded context and outcome, with nothing to declare; `@metrics.counts` / `sums` / `measures` on a use case by field reference (`field_path(Command).field`); Prometheus `/metrics` (`sincpro-framework[prometheus]`) or OTLP (`[opentelemetry]`), picked by `OTEL_METRICS_EXPORTER` — [guide](docs/application_components/metrics.md).
- Independent: you can enable traces, errors, both, or neither.

## ⚙️ Features vs. Application Service

- **Feature**: Represents a discrete, self-contained use case focused on specific functionality, easy to develop and
  maintain.
- **ApplicationService**: Orchestrates multiple features for broader business objectives, providing reusable components
  and workflows.

The registration binds a DTO to its handler, so an ApplicationService can invoke a Feature
through `self.feature_bus` and the Feature keeps the same validation, context and policies.
[Features and ApplicationServices](docs/core/features.md) · [Execution lifecycle](docs/core/execution.md)

## 🗂️ A service, file by file

The quick-start payments context, laid out as every Sincpro service is. The context owns a
bus; `infrastructure/` wires it; `services/` holds one use case per file; `domain/` and
`adapters/` exist only when something goes in them.

```plaintext
my_service/
├── conf/my_service.yml                 # the one settings document
├── domains/
│   ├── common/                         # foundational context, shared by the others
│   └── payments/
│       ├── __init__.py                 # 1. creates the bounded context  2. imports services
│       ├── settings.py                 # PaymentsSettings
│       ├── adapters/
│       │   └── cybersource.py          # how a card gets charged
│       ├── domain/
│       │   └── charge.py               # the rules of a charge
│       ├── infrastructure/
│       │   ├── dependencies.py         # the only file that chooses adapters
│       │   └── framework.py            # typed Feature / ApplicationService bases
│       └── services/
│           ├── __init__.py             # imports every use case
│           ├── tokenize_card.py        # a Feature
│           └── pay_with_card.py        # an ApplicationService
└── entrypoints/
    └── http/app.py                     # optional: publishes the buses over HTTP
```

A library imported in-process (an SDK) uses `apps/<bounded_context>/` instead of `domains/<bounded_context>/`
and has no `entrypoints/`; a service with truly one context puts the layers at the package root.
[The three layouts](docs/core/application-architecture.md#the-shape-of-a-service)

### `adapters/cybersource.py` — how things get done

```python
from decimal import Decimal


class CyberSourceProcessor:
    """The one facade of this adapter module: what dependencies.py registers."""

    def tokenize(self, card_number: str, expiration: str) -> str: ...

    def charge(self, token: str, amount: Decimal) -> str: ...
```

### `domain/charge.py` — the rule on the type it constrains

```python
from dataclasses import dataclass
from decimal import Decimal

from sincpro_framework.ddd import DomainError


class CreditLimitExceeded(DomainError):
    """An expected refusal: every wire answers it as such, and it is not reported as a bug."""


@dataclass(frozen=True)
class Charge:
    amount: Decimal
    credit_limit: Decimal

    def check_limit(self) -> None:
        if self.amount > self.credit_limit:
            raise CreditLimitExceeded(f"{self.amount} exceeds the credit limit {self.credit_limit}")
```

### `infrastructure/dependencies.py` — Adapter Registration

Declare every adapter in one place and expose a `DependencyContextType`. That class is **never
instantiated**: it is mixed into the context's bases so every Feature sees its dependencies typed.

```python
from sincpro_framework import BoundedContext

from my_service.domains.common import common
from my_service.domains.payments.adapters.cybersource import CyberSourceProcessor


class PaymentsDependencyContextType:
    processor: CyberSourceProcessor
    common: BoundedContext  # a lower bounded context, called like any other


def register_dependencies(
    bounded_context: BoundedContext[PaymentsDependencyContextType],
) -> None:
    bounded_context.add_dependency("processor", CyberSourceProcessor())
    bounded_context.add_dependency("common", common)
```

### `infrastructure/framework.py` — the typed bases of the context

**A rule for every bounded context:** combine the framework base classes with
`DependencyContextType` using multiple inheritance, and let every Feature, ApplicationService and
repository hook of the context inherit these bases — never `sincpro_framework`'s directly — so each
one inherits the typed attributes. Each also takes the request's context type as a parameter —
`Feature[Command, Response, MyContext]`, `Hook[MyContext]` — for a typed `self.context`.

```python
from sincpro_framework import ApplicationService as _ApplicationService
from sincpro_framework import DataTransferObject  # re-exported for the services
from sincpro_framework import Feature as _Feature, BoundedContext
from sincpro_framework.ddd import Hook as _Hook

from .dependencies import PaymentsDependencyContextType, register_dependencies


class Feature(_Feature, PaymentsDependencyContextType):
    pass


class ApplicationService(_ApplicationService, PaymentsDependencyContextType):
    pass


class Hook(_Hook, PaymentsDependencyContextType):
    """Base repository hook of this context: typed deps, `self.context`, `self.bounded_context`."""


def config_payments_framework(name: str) -> BoundedContext[PaymentsDependencyContextType]:
    bounded_context = BoundedContext[PaymentsDependencyContextType](name)
    register_dependencies(bounded_context)
    return bounded_context
```

**Hooks are lazy, like the bus.** A repository reads its hooks the first time it saves or reads,
not when it is built — so it is registered in `dependencies.py` like any other dependency, and a
hook imports its base from the context, as a Feature does:

```text
services/hooks/__init__.py      payments_hooks = Hooks()
services/hooks/charges.py       from my_service.domains.payments import Hook
                                @payments_hooks.on(Payment) class NumbersReceipts(Hook): ...
infrastructure/dependencies.py  payments_hooks.inject(bounded_context)
                                bounded_context.add_dependency("repository", Repository(database, payments_hooks))
```

### `__init__.py` — Bootstrap the Bounded Context

The order is load-bearing: create the bounded context first, then import the services so each
`@payments.feature` decorator registers against that instance. What needs the handlers — access
rules, interceptors, error handlers — comes next; gateways last. A registration made after its bus
was built answers from the next execution, and a mistake in it waits until then.

```python
from .infrastructure.framework import (
    ApplicationService,
    DataTransferObject,
    Feature,
    config_payments_framework,
)

payments = config_payments_framework("payments")

from . import services  # noqa: E402, F401 — after the bounded context exists
```

### `services/tokenize_card.py` — a Feature: one use case, one file

The Command, the Response and the handler live together. Another service may import the DTOs,
never the handler: it executes the Command on the bus.

```python
from my_service.domains.payments import DataTransferObject, Feature, payments


class CommandTokenizeCard(DataTransferObject):
    card_number: str
    expiration: str


class ResponseTokenizeCard(DataTransferObject):
    token: str


@payments.feature(CommandTokenizeCard)
class TokenizeCard(Feature):
    def execute(self, dto: CommandTokenizeCard) -> ResponseTokenizeCard:
        token = self.processor.tokenize(dto.card_number, dto.expiration)
        return ResponseTokenizeCard(token=token)
```

### `services/pay_with_card.py` — an ApplicationService: use cases that succeed together

It asks the `common` context through its bus, checks the rule on the domain type, and composes a
Feature of its own bus through `self.feature_bus`, which keeps that Feature's validation,
context and policies.

```python
from decimal import Decimal

from my_service.domains.common.services.customers import CommandGetCustomer, ResponseGetCustomer
from my_service.domains.payments import ApplicationService, DataTransferObject, payments
from my_service.domains.payments.domain.charge import Charge
from my_service.domains.payments.services.tokenize_card import CommandTokenizeCard, ResponseTokenizeCard


class CommandPayWithCard(DataTransferObject):
    customer_id: str
    card_number: str
    expiration: str
    amount: Decimal


class ResponsePayWithCard(DataTransferObject):
    transaction_id: str


@payments.app_service(CommandPayWithCard)
class PayWithCard(ApplicationService):
    def execute(self, dto: CommandPayWithCard) -> ResponsePayWithCard:
        customer = self.common(CommandGetCustomer(customer_id=dto.customer_id), ResponseGetCustomer)
        Charge(amount=dto.amount, credit_limit=customer.credit_limit).check_limit()

        card = self.feature_bus(
            CommandTokenizeCard(card_number=dto.card_number, expiration=dto.expiration),
            ResponseTokenizeCard,
        )
        return ResponsePayWithCard(transaction_id=self.processor.charge(card.token, dto.amount))
```

### Executing a use case — the same call from every caller

```python
from decimal import Decimal

from my_service.domains.payments import payments
from my_service.domains.payments.services.pay_with_card import CommandPayWithCard, ResponsePayWithCard

paid = payments(
    CommandPayWithCard(customer_id="C-1", card_number="4111111111111111", expiration="12/29", amount=Decimal("120")),
    ResponsePayWithCard,
)
```

A script, a test, a cron, a queue consumer and another context write exactly this line. A REST
route or an MCP tool is the same handler with an exposure decorator, published by a gateway in
`entrypoints/` ([Entrypoints](#entrypoints)). This exact layout runs as a test in
[Application architecture](docs/core/application-architecture.md#executable-example).

### Testing Dependency Consistency

Every name a Feature or ApplicationService declares — on itself or on the
`DependencyContextType` it inherits — has to be registered with `add_dependency`, or the handler
fails the first time it runs. One assertion checks the whole bus, every handler at once:

```python
# tests/payments/test_framework_setup.py
from sincpro_framework.test_environment.unit import unregistered_dependencies

from my_service.domains.payments import payments


def test_every_declared_dependency_is_registered():
    assert unregistered_dependencies(payments) == {}
```

A failure names each handler with the dependencies it declares and nobody registered. The
framework's own attributes (`feature_bus`, `context`, the logger) are never reported.

### Handler Lifetime — one instance serves every execution

A `Feature` or `ApplicationService` is built **once** per generation of its `BoundedContext` and
reused by every execution, on every thread — a registration after the bus was built makes a new
generation, with new instances. Anything written to `self` inside `execute` is therefore shared:
two concurrent calls overwrite each other's value, and the next call sees the last one.

```python
# ❌ request data on self — concurrent executions read each other's value
def execute(self, dto):
    self.order = self.repository.get(Order, dto.order_id)
    return self._total()

# ✅ request data in locals — self holds only the injected dependencies
def execute(self, dto):
    order = self.repository.get(Order, dto.order_id)
    return self._total(order)
```

`self.context` is safe: it is isolated per execution.

### Testing Real Flows — One Service, Several, or a Web

`sincpro_framework.test_environment` drives a test by Plan, Do, Check, Act on the real application:

```python
def test_a_payment_the_bank_does_not_answer_stays_pending(environment):
    payment = environment.data.populate(PendingPaymentDataset(amount=150))            # Plan
    gateway = environment.get_dependency(PaymentGateway)
    environment.proxy.apply_monkey_patch(
        MonkeyPatch(method=gateway.charge_payment, behavior=RaiseError(ErrorKind.TIMEOUT))
    )
    with pytest.raises(TimeoutError):                                                 # Do
        payments(CommandChargePayment(payment_id=payment.payment_id))
    executions = environment.proxy.executions.payments                                # Check
    assert executions.count_executions(CommandChargePayment) == 1
    # Act: the patch removed, the rules verified, the data cleaned — by the fixture
```

The patch reaches that test alone, in every replica and worker. A client for Python, TypeScript or
JavaScript is generated from the application. Specification:
[Test environment](docs/application_components/test-environment.md). Where each test goes, the browser's
included, and a feature written test first: `python -m sincpro_framework.test_environment guide`.

### Swapping a Dependency in a Test

`override_dependencies` keeps the production wiring and replaces only the adapters the test
names, for the length of the block. Every Feature and ApplicationService of that bus sees the
double, and so does `framework.deps`; the real adapter is back afterwards, even if the test
fails. A name that was never registered is refused, so a typo cannot leave the real adapter
talking to the outside world.

```python
from sincpro_framework.test_environment.unit import override_dependencies

from my_service.domains.payments import payments
from my_service.domains.payments.services.pay_with_card import CommandPayWithCard, ResponsePayWithCard


class FakeProcessor:
    def __init__(self):
        self.charged = []

    def tokenize(self, card_number, expiration):
        return "tok-test"

    def charge(self, token, amount):
        self.charged.append(amount)
        return "txn-test"


def test_a_payment_charges_the_tokenized_card_once():
    processor = FakeProcessor()

    with override_dependencies(payments, processor=processor):
        paid = payments(
            CommandPayWithCard(customer_id="C-1", card_number="4111111111111111", expiration="12/29", amount=10),
            ResponsePayWithCard,
        )

    assert paid.transaction_id == "txn-test"
    assert processor.charged == [10]
```

It patches the instances the bus holds, so it is meant for tests, not for live traffic.

### Asserting What a Use Case Published

`RecordingQueue` is a queue like any other: put it behind the `Publisher` the bus already
takes, and it keeps every event in order — handing each one on to the queue it wraps, when
given one, so the subscribers still hear it.

```python
from sincpro_framework.event_driven import Publisher, Subscriber
from sincpro_framework.event_driven.adapters.sync_queue import SyncQueue
from sincpro_framework.test_environment.unit import RecordingQueue


def test_issuing_publishes_invoice_issued():
    published = RecordingQueue(SyncQueue(Subscriber(accounting)))
    billing = build_billing(publisher=Publisher(published))

    billing(CommandIssue(invoice_id="F-1"))

    assert [one.invoice_id for one in published.of(InvoiceIssued)] == ["F-1"]
```

### Checking Imports and Layers

Two checks read the package's source — without importing it, so an SDK that opens a network
connection on import is safe to check — and return what they find:

```python
from sincpro_framework.test_environment.unit import import_cycles, layer_violations


def test_no_import_cycles():
    assert import_cycles("my_service") == []


def test_layers():
    assert layer_violations("my_service") == []
```

`import_cycles` reports modules that import each other while loading, e.g.
`my_service.domain.codes → my_service → my_service.domain.codes`. Imports inside a function or under
`if TYPE_CHECKING:` are not counted — they are how a cycle is deliberately broken. The
bootstrap this framework asks for (the context `__init__` creates the bus, then imports
`services`, which take the bus back) is not a cycle while the bus is bound before that import.

`layer_violations` applies the layering conventions. A module belongs to the first
`domain` / `adapters` / `services` / `infrastructure` / `entrypoints` in its path, and to the
context named by the path before it:

| Rule | Meaning |
|---|---|
| `domain-is-vocabulary` | `domain/` imports only `domain/` of its own context |
| `adapters-are-independent` | files inside one folder under `adapters/` may import each other, and that folder exposes one facade. A different adapter module is not imported |
| `services-reused-through-bus` | a registered Feature/ApplicationService class, or a function, is never imported from a service module — its DTO goes on the bus. DTO names are free (`Command…`, `Query…`, anything) |
| `entrypoints-are-outermost` | only entrypoints import entrypoints |
| `contexts-are-acyclic` | two contexts never depend on each other |
| `common-imports-no-context` | a context named `common` imports no sibling context |

They are conventions, not a cage: pass the ones a project does not follow in `ignore`.

```python
assert layer_violations("my_service", ignore=["adapters-are-independent"]) == []
```

**Fixing a cycle.** Break it where the dependency points the wrong way, not with a local
import:

- **Two modules share a type** → move the type down, into the `domain/` both already import.
- **A module takes a name from its package `__init__`** → bind that name before the
  `__init__` imports anything that leads back to the module (the bus goes first), or import
  it from the module that defines it.
- **Two contexts need each other** → the more foundational one stops reaching up: move the
  shared piece into it, or pass the value in the Command.
- **An adapter module needs a different adapter module** → a Feature composes both; the
  record they exchange goes to `domain/`. Files inside one folder under `adapters/` may
  import each other, and that folder exposes one facade.

---

## ⚠️ Error Handling

The framework provides three independent error handler scopes: **global** (framework bus), **feature**, and **app service**. Register a handler with the corresponding method — handlers can be added before or after the first execution; after, they answer from the next execution. The whole component: [docs/core/failures.md](docs/core/failures.md).

### Basic usage

An error handler receives the exception. Return a value to suppress it:

```python
from sincpro_framework import BoundedContext

billing = BoundedContext("billing")

def handle_error(error: Exception):
    return {"error": str(error)}  # suppresses the exception

billing.add_global_error_handler(handle_error)
```

### Scoped handlers

Each scope intercepts only the errors produced at that level:

```python
# Only feature errors
billing.add_feature_error_handler(feature_handler)

# Only app service errors
billing.add_app_service_error_handler(app_service_handler)

# Everything that reaches the root bus
billing.add_global_error_handler(global_handler)
```

### Registration lifecycle

Handlers can be registered at any point — before the bus is built or after; after, they answer from the next execution:

```python
billing = BoundedContext("billing")

billing.add_global_error_handler(base_handler)  # before first execution

billing(some_dto)  # first call triggers build

billing.add_global_error_handler(extra_handler)  # after build — from the next execution
```

---

### 🔗 Advanced: Handler chaining

Every call to `add_*_error_handler` adds the handler to a chain. The **first registered handler executes first**. If it re-raises, the framework automatically delegates to the next handler in the chain.

| Registration order | Role | Executes |
|---|---|---|
| `add(h1)` first | Auth — intercepts auth errors early | First |
| `add(h2)` second | Logging — records the error, then delegates | Second |
| `add(h3)` third | Base — produces the structured error response | Last |

#### Example: three-layer chain

```python
# Registration order: auth → observability → base
# Execution order: auth → observability → base

def auth_handler(error: Exception):
    """First — intercepts auth errors; delegates everything else."""
    if isinstance(error, AuthenticationError):
        return {"ok": False, "detail": "unauthenticated", "code": 401}
    raise error  # delegates to observability_handler

def observability_handler(error: Exception):
    """Second — logs error, then delegates to base_handler."""
    log.error("unhandled error", exc_info=error)
    raise error  # delegates to base_handler

def base_handler(error: Exception):
    """Last — always returns a structured error, never raises."""
    return {"ok": False, "detail": str(error)}

billing.add_global_error_handler(auth_handler)          # 1st = runs first
billing.add_global_error_handler(observability_handler) # 2nd
billing.add_global_error_handler(base_handler)          # 3rd = final fallback
```

## Persistence (ORM)

`sincpro_framework.ddd` defines the domain and repository vocabulary. Install
`sincpro-framework[sqlalchemy]` for SQLAlchemy mapping and repositories.

### What it covers

| Capability | How |
|---|---|
| Aggregates | A plain `@dataclass` that inherits `Entity`: `id` (UUID v7), `created_at`, `updated_at`, `version` |
| Relations | Read from the annotations and the foreign keys: many2one, one2many, many2many, another context's bus, any function |
| Extension | A subclass of an aggregate keeps its inherited fields in the parent's table, its own in its table |
| Writes | `save` one or many, `remove`, `archive`; a stale write is refused (`StaleAggregate`) |
| Transactions | `repository.context()`: one unit of work, commits together or not at all |
| Reads | `get`, `get_by`, `exists`, `first`, `one`, `count`, `pluck`, `distinct`, `search`, `fetch_all`, `stream`; `one` with no match is `AggregateNotFound` (404); `get`, `first`, `one`, `get_by` and `search` claim rows with `for_update` / `skip_locked` / `nowait` |
| Queries | `Criteria`: filters, `all` / `any` / `negate`, ordering, cursor or offset pages, what to bring back of each record |
| Aggregation | `measures`, `group_by`, `pivot`, `export`, `explain` |
| Multi-tenant | Tenant isolation as a data filter on every read and write — [tenancy](docs/application_components/identity/tenancy.md); `narrowed(criteria)` for a repository restricted by hand |
| Hooks | `Rule` functions and `Hook` classes on `before_*` / `after_*` of every write and read |
| Mixins | `ArchivableMixin`, `AuditedMixin` (who wrote it), `ChangeTrackingMixin` (what changed) |
| Domain events | Recorded by the aggregate, published by a Feature, answered by other buses |
| Event table | A domain event is an entity: one table per bounded context (`template_table.event_table`, `map_events`), kept by `save` with the change |
| Delivery | `publish_on_commit=` hands the `DeliverableEventMixin` events of a write to a `Publisher` once it committed and stamps `delivered_at` on the row; `Publisher(queue, forwarding=True)` holds and sends in order while the broker is down |
| Event sourcing | `EventSourcedMixin`: rebuilt from its events by `get`, appended by `save`, `entity_version` against two writers |
| Testing | `MemoryRepository`: the same vocabulary with no database, a unit of work included — `context()` commits or puts back, `for_update` holds rows across threads |

### Example

```python
from dataclasses import dataclass

from sqlalchemy import Column, Integer, Text
from sqlalchemy.orm import registry

from sincpro_framework.ddd import Criteria, Entity, EntityCollection
from sincpro_framework.data_layer.orm import Database, Repository, map_aggregates, template_table


@dataclass
class Product(Entity):                     # id, created_at, updated_at, version come from Entity
    name: str = ""
    price: int = 0


class Products(EntityCollection[Product]): ...


catalog = registry()
product_table = template_table.entity_table(
    "product",
    catalog.metadata,
    Column("name", Text, nullable=False),
    Column("price", Integer, nullable=False),   # cursor pagination requires non-null order columns
)
map_aggregates(catalog, {Product: product_table})

database = Database("sqlite:///catalog.sqlite3")
catalog.metadata.create_all(database.engine)          # a project runs its migrations instead
repository = Repository(database)                     # add_dependency("repository", repository)

repository.save([Product(name="Coffee", price=30), Product(name="Tea", price=20)])

page = repository.search(Products, Criteria.model_validate({
    "selection": {"field": "price", "operator": ">", "value": 25},
    "order": [{"field": "price", "descending": True}],
    "pagination": {"limit": 10},
}))
print([product.name for product in page.items])        # ['Coffee']
```

### How to, by topic

The [billing repository guide](docs/core/persistence/guide.md) starts with a domain model and
builds through mapping, queries, hooks, transactions and events. Its examples run in the
[test suite](tests/docs/test_persistence_guide.py).

| If you need to... | Read |
|---|---|
| Map aggregates, load relations and inject the repository | [Build a billing repository](docs/core/persistence/guide.md) |
| Filter, order, page, aggregate or choose which archived rows to include | [Criteria and query semantics](docs/core/persistence/criteria.md) |
| Group writes, lock rows or recover from contention | [Transactions, concurrency and recovery](docs/core/persistence/transactions.md) |
| Control record visibility and what can be read or written | [Row scope, fields and archive lifecycle](docs/core/persistence/access.md) |
| Say what an entity computes and what has to be true of it, or ask another system before each write | [Rules of an entity](docs/core/persistence/rules.md), [hooks](docs/core/persistence/hooks.md) |
| Track changes, reconstruct an aggregate or deliver committed events | [Domain events and delivery](docs/application_components/events.md), [billing repository guide](docs/core/persistence/guide.md) |
| Add fields to an aggregate of another module, without editing it | [Entity extensions](docs/core/persistence/extensions.md) |

### Active Record

A selection with domain meaning, such as `Due.pending_of(member)`, can live on the model so
every Feature uses the same definition of pending. The bounded context opts in by binding its
own `ActiveRecordMixin` subclass to the repository it already uses with
`configure_active_record_model(DuesModel, repository)`. Models that inherit the context's
mixin use that same repository for `get`, `search`, `count` and `save`, including its hooks,
access rules and version checks. A model fails with a configuration error if its mixin is unbound.

The Feature still owns transactions spanning several operations. Calls on a model join the
repository's unit of work when one is open, and a model method can use
`repository_session()` to group its own writes. When the repository supports analytics,
`Due.measures(criteria, total=("sum", "amount"))` computes a named measure in the store.
[Active Record](docs/core/persistence/active-record.md)

## Crons

A cron is one more caller of the buses, like an RPC method: a class registered on the registry of
its bounded context, the buses it orchestrates injected by name.

```python
from sincpro_framework.entrypoints.adapters.cron import (
    Cron as _Cron,
    CronGateway,
    CronProcess,
    Crons,
    Tick,
)


class CronDependencyContextType:
    cybersource: BoundedContext


class Cron(_Cron, CronDependencyContextType):          # the bounded context's base cron
    pass


cron_payments = Crons[CronDependencyContextType]("cron-payments")
cron_payments.add_dependency("cybersource", cybersource)


@cron_payments.cron("0 2 * * *", timezone="America/La_Paz")
class ReconcileTransactions(Cron):
    def run(self, tick: Tick) -> None:
        self.cybersource(CommandReconcile(day=tick.scheduled_for.date()))


def build_crons() -> CronGateway:                       # module-level: runs in the child
    return CronGateway([cron_payments])


crons = CronProcess(build_crons).start()                # at startup; crons.stop() at shutdown
```

| | |
|---|---|
| When | a five-field expression in a timezone (DST handled) or `every=timedelta(…)` |
| Where | `CronProcess`: a spawned child running the in-memory orchestrator — looks every 5 s (`jitter=` optional), a thread per run (`workers=` caps them) |
| Once per tick | the first claim of `(name, scheduled_for)` in `runs` wins; `tick.once(key)` for one step. In memory by default; crons on several replicas share a `CronRuns` the project implements |
| Policies | `overlap` (`SKIP` / `ALLOW`), `missed` (`SKIP` / `RUN_LATEST` / `RUN_ALL`) within `missed_window` |
| Seeing it | the registry's own logger and spans; `gateway.plan(until)`, `gateway.status()` |
| Testing | `ManualClock` — time moves when the test says so |

The whole of it, runnable: [Cron](docs/entrypoints/cron.md).

## Migrations

The project writes each migration step; the framework orders every chain of every context and
store into one timeline and moves the whole system along it.

```python
from pathlib import Path

from sincpro_framework.data_layer.migrations import BoundedContextMigrations, Migrations, command_line
from sincpro_framework.data_layer.orm.sqlalchemy.adapters.migrations.engine import (
    AlembicEngine,
)

billing_migrations = BoundedContextMigrations("billing", Path("domains/billing/entrypoints/migrations"))
billing_migrations.store("main", AlembicEngine(billing_tables, database))

migrations = Migrations([common_migrations, billing_migrations])      # entrypoints/migrations.py
raise SystemExit(command_line(migrations))                           # status, upgrade, downgrade …
```

| | |
|---|---|
| Order | each chain in its own order, `requires` first, the oldest UUIDv7 among the rest |
| Where it stands | per store, read from the store: up to date, behind, ahead, dirty |
| Moving | `upgrade [--to]`, `downgrade --to` across every context and store; irreversible steps refuse |
| Any store | implement `MigrationEngine` — five methods; `InMemoryEngine` for tests |
| CI | `check`: edited bodies, forked chains, drift |

The whole of it, runnable: [Migrations](docs/core/persistence/migrations.md).

## Data analysis

The same question never sent to the database twice: a read is held, continued page by page, and
narrowed without asking again. A utility, not an engine — the computing is pandas', polars' or
DuckDB's.

```python
from sincpro_framework.data_layer.data_analysis import QueryCache

cache = QueryCache(max_rows=2_000_000)
page = cache.fetch(repository, InvoiceLine, posted)                  # one read
more = cache.fetch(repository, InvoiceLine, posted, pages=3)         # only pages 2 and 3
sales = cache.fetch_all(repository, InvoiceLine, posted)             # complete
sales.narrow({"field": "journal", "operator": "=", "value": "SAL"})  # no read at all
polars.DataFrame(sales)                                              # or sales.to_parquet()
```

| | |
|---|---|
| Key | `repository.fingerprint(target, criteria)` — filter, order, mask and scope; never the page |
| Pages | read with the keyset cursor and without a count, merged by `id` |
| Narrowing | only on a complete frame — `NotComplete` otherwise |
| Out | Parquet, Arrow IPC, columnar JSON with exact decimals, `__arrow_c_stream__`; `version` is an ETag |
| Extra | the core needs nothing; Parquet and Arrow need `[data-analysis]` (pyarrow) |

The whole of it, runnable: [Analyse and export](docs/application_components/analytics.md).

## Runtime use cases

A use case stored as source — its Commands, its Responses and the one handler that answers them
— loaded onto the bus without a deploy. The source runs as application code, so the same trust
boundary applies to the stored definition as to a handler shipped in the package.

```python
from sincpro_framework.plugins.runtime_use_cases import BusRegistry, RuntimeUseCase

registry = BusRegistry(billing, store)                              # the code's bus + what is stored
registry.check(RuntimeUseCase(name="quote", source=source, version=2))          # refused before it is saved
store.save(RuntimeUseCase(name="quote", source=source, version=2))
registry.reload()                                                   # a new generation, swapped in whole
registry.execute("sincpro_runtime.billing.quote.CommandQuote", {"amount": 100})
```

| | |
|---|---|
| Truth | the Python source; the Command is the one `execute` declares |
| Generations | `billing.fresh()` plus what is stored, built beside the one answering, swapped with one assignment |
| Refused | syntax, imports, module body, a Command the code already answers — named with its version |
| Code | a stored use case imports the code's Commands, calls its Features, `replaces=` one of them |
| Store | `UseCaseStore` (`active`, `save`) — `InMemoryUseCases` in the core, `DatabaseUseCases` in `orm` (`[sqlalchemy]`), or yours |

The whole of it, runnable: [Load use cases while the service runs](docs/application_components/runtime-use-cases.md).

## 📖 Documentation: living specifications

The documentation is the **specification** of the framework, not a manual written after it. Each
component has **one owning page** that says what is true at this revision, and a change to a
promise updates that page in place in the same pull request — no annex, no second document, no
"what changed" notes. The history lives in git, and a service pinned to an older release reads the
specification at that tag.

Every component page answers two readers in the same order — the one learning the component and
the one using it every day:

| # | Section | What it gives you |
|---|---|---|
| 1 | **The problem** | A concrete business scenario — an invoice, a payment, a ticket sale — and what goes wrong without the component |
| 2 | **The engineering concept** | The industry name, with its canonical source (Evans, Fowler, Vernon, Hohpe, an RFC) |
| 3 | **How the industry solves it** | Two to four known approaches (Django, Spring, Celery, Temporal, Odoo…) and their trade-offs |
| 4 | **How Sincpro does it, and why** | The decisions and the reason behind each, verified against the code |
| 5 | **A flow diagram** | For any non-trivial flow |
| 6 | **An executable example** | Python that runs, top to bottom, in the test suite: an example that drifts from the code fails CI |
| 7 | **Reference** | Every public name, option, error and guarantee |
| 8 | **What it does not do** | The honest limits |

Links and imports in every page are checked by the test suite too. How a page is written and
maintained: [Maintain the documentation](docs/core/documentation.md).

The [documentation home](docs/README.md) follows an operation end to end and indexes every
specification by topic:

- [Core](docs/core/README.md) — the architecture, the domain model, execution, context, failures and persistence.
- [Application components](docs/application_components/README.md) — the capabilities a service composes.
- [Entrypoints](docs/entrypoints/README.md) — protocol bindings, scheduled work, workers and deployment.

The [OpenWiki index](openwiki/index.md) is generated from repository evidence. The `Makefile`
runs a pinned OpenWiki CLI through `npx` (Node 22 or newer). Its scope is set in
[OpenWiki instructions](openwiki/INSTRUCTIONS.md) and [the ignore file](.openwikiignore).
The generator reads `OPENAI_COMPATIBLE_API_KEY` from the environment or `~/.openwiki/.env`.

```bash
make docs-init   # first generation
make docs        # regenerate manually
make docs-view   # local graph and Markdown explorer
```

## Entrypoints

A gateway publishes operations from the bus. The use case keeps the same DTO, handler, access
checks and transaction regardless of which caller invokes it. By default, a gateway exposes
operations with a binding for its protocol. `Exposure.CATALOG` publishes the eligible catalog,
and `@internal` keeps an operation private to the application.
[Entrypoint specifications](docs/entrypoints/README.md)

| Caller | What the framework publishes | Specification |
|---|---|---|
| HTTP client | REST resources and an OpenAPI contract, on FastAPI | [REST](docs/entrypoints/rest.md) · [REST resources](docs/entrypoints/resources.md) |
| JSON-RPC client | Named operations such as `payments.charge_card`, with OpenRPC discovery | [JSON-RPC](docs/entrypoints/rpc.md) |
| gRPC client | Unary methods such as `/payments.v1.PaymentsService/ChargeCard`, with reflection and health | [gRPC](docs/entrypoints/grpc.md) |
| AI agent | Typed tools, such as `charge_card`, whose descriptions come from the operation's documentation | [MCP](docs/entrypoints/mcp.md) |
| Broker | Dispatch to a registered operation and acknowledgement or retry based on the outcome | [Queue entrypoint](docs/entrypoints/queue.md) |
| Clock or worker | Scheduled calls and resident loops | [Cron](docs/entrypoints/cron.md) · [Workers](docs/entrypoints/workers.md) |

Export the published contract to generate clients or compare deployments. Use the service map
to see where operations run, and readiness to decide whether an instance should receive traffic.
[Public catalogs and generated clients](docs/entrypoints/contracts.md) · [Deployment](docs/entrypoints/deployment.md) · [Liveness and readiness](docs/entrypoints/readiness.md)

### Bounded contexts across services

When Billing moves to another service, the caller still writes
`billing(CommandIssueInvoice(...), ResponseIssueInvoice)`. The deployment places Billing with a
context map. `SINCPRO_CONTEXT_MAP` can override the address per context.

```yaml
context_map:
  - bounded_context: billing
    at: grpcs://billing.internal:443?timeout=5
```

The Billing service hosts the context with `billing.serve(address)`. `Attach.THREAD` runs the
host beside an existing server, `serve_bounded_contexts(..., Attach.PROCESS)` attaches a subprocess, and
`open_host_routes([billing])` mounts the HTTP host on an app. A gRPC host can terminate TLS
directly with `tls=HostTls(certificate_chain, private_key)`. The call forwards the DTO and its
execution context. The host validates the DTO and runs its own unit of work. Callers receive
typed results and recognized domain errors, and transport failures describe whether the host
may already have accepted the call. [Remote bounded contexts](docs/entrypoints/remote-contexts.md)

## Observability

The bus always instruments. Extras and env vars only decide **where** data goes.

| Signal | Extra | Env | Backend |
|---|---|---|---|
| Logs (`trace_id` / `span_id`) | none | — | stdout / your logger |
| Tracing (spans) | `[opentelemetry]` | `OTEL_EXPORTER_OTLP_ENDPOINT` | Tempo / Jaeger |
| Errors (exceptions) | `[sentry]` | `SENTRY_PYTHON_DSN` (framework conf) | GlitchTip / Sentry |
| Metrics (every use case, plus what it declares) | `[prometheus]` / `[opentelemetry]` | `OTEL_METRICS_EXPORTER` | Prometheus `/metrics` / OTLP |

- **Nothing has to be called.** Building a `BoundedContext` configures it from the environment: the
  endpoint, the DSN, the release and the tenant. A missing extra, endpoint or collector turns a
  signal off; the bus still runs and still raises.
- **Without any extra**, every log line of one execution carries its `trace_id` and `span_id`,
  also readable in a handler as `self.context.get("trace_id")`.
- **A failure is logged once**, by the outermost bus, with the handler, layer and bounded
  context that raised it, however many ApplicationServices or buses it crossed.
- **What reaches GlitchTip is what nobody expected**: a crash, a `ProgrammingError`, a service
  that did not answer. A `ClientError` or `DomainError` is written for the caller and stays out.
- **Each bus has its own tracer provider** and never takes the host's global one, so a framework
  embedded in Odoo or FastAPI keeps its spans apart; `with_trace()` opens a trace by hand — fresh,
  from an upstream `traceparent`, or with explicit IDs.

[Observability](docs/application_components/observability.md) ·
[Measure a use case, and describe each run](docs/application_components/metrics.md) ·
[Failures and error handlers](docs/core/failures.md)

## Configuration or settings

A project's configuration is one document — a YAML file plus the environment — and a settings
class is any `SincproConfig`. `build_config_obj(Shape, file, path)` builds one from the document;
the full guide is [docs/core/settings.md](docs/core/settings.md).

```python
from sincpro_framework.settings import SincproConfig, build_config_obj


class PostgresConf(SincproConfig):
    host: str = "localhost"
    port: int = 5432
    user: str = "my_user"


class MyConfig(SincproConfig):
    log_level: str = "DEBUG"
    token: str = "default_my_token"
    postgresql: PostgresConf = PostgresConf()


config = build_config_obj(MyConfig, "/path/to/your/config.yml", "my_project")
```

```yaml
my_project:
  log_level: "INFO"
  token: "$ENV:MY_SECRET_TOKEN"
  postgresql:
    host: localhost
    port: 12345
```

`path` names the project's section of the file (optional: without it the whole file is the
section) and may be dotted to reach a section inside it. A nested class is read from the section
of its name; one with a default keeps it when its section is absent. The object is assignable
unless its class sets `model_config = ConfigDict(frozen=True)`.

### Environment variables

`$ENV:NAME` reads the variable. When it is unset, or holds what the field cannot accept, the field
takes its default and an info line is logged — the settings are built at import time, and a typo
in one deployment variable never makes the process fail to start:

```python
class ApiConfig(SincproConfig):
    api_key: str = "dev_default_key"

# config.yml:  api_key: "$ENV:API_KEY"
# API_KEY unset → info: "Environment variable [API_KEY] is not set for field [api_key].
#                        Using default value: dev_default_key"
```

A root class that declares `env_prefix: ClassVar[str] = "PAYMENTS"` also reads variables by path
(`PAYMENTS__QR__TIMEOUT` sets `qr.timeout`); without it, nothing is read by path.

### A project with bounded contexts

The shared settings, a class per context inheriting them, and the global holding every context:

```python
class SharedSettings(SincproConfig):
    environment: Environment = Environment.TEST


class QRSettings(SharedSettings):
    timeout: float = 10.0


class PaymentsSettings(SharedSettings):
    qr: QRSettings


settings = build_config_obj(PaymentsSettings, FILE, "sincpro_payments_sdk")   # the global
qr_bus.add_dependency("settings", settings.qr)                                  # a context's own
qr = build_config_obj(QRSettings, FILE, "sincpro_payments_sdk.qr")             # a shape alone
```

A section inherits a shared field it does not set (`qr.environment`) from the nearest section
above, and overrides it by setting it. Everything required and missing is one validation error
naming each path. `Secret[str]` masks a value everywhere it is printed. `describe_settings(settings)`
lists each value with where it came from — file, section inherited, variable or default.
`sincpro_framework.test_environment.unit.settings_scope_violations` reports a context reading another context's
section, for a team that wants the rule. A shared class inheriting `FrameworkSettings` hands the
framework its log, OTLP, Sentry and release settings — no `framework_settings.x = …` lines.

## 📦 Variables

The framework reads its defaults from
[sincpro_framework_conf.yml](sincpro_framework/settings/conf/sincpro_framework_conf.yml).
These settings control logging, tracing, metrics and error reporting.

- `otlp_endpoint`: OTLP exporter endpoint for distributed tracing. Resolved from `OTEL_EXPORTER_OTLP_ENDPOINT` env var. Default: `null` (tracing disabled). Requires `sincpro-framework[opentelemetry]`.
- `otlp_headers`: headers the OTLP exporters send, `key=value,key2=value2` (values percent-decoded). Resolved from `OTEL_EXPORTER_OTLP_HEADERS`. A `Secret`: masked in `describe_settings`. Default: `null`, and the exporter reads the same variable by itself. Behind a gateway it is whatever the gateway asks for — a Kong `key-auth` takes `apikey=<key>`, not `Authorization: Bearer`.
- `otlp_protocol`: `grpc` or `http/protobuf`. Resolved from `OTEL_EXPORTER_OTLP_PROTOCOL`. Default: `null` — gRPC, and HTTP when the gRPC exporter is not installed. With `http/protobuf` a bare endpoint (`https://otlp.example`) gets `/v1/traces` and `/v1/metrics`; one with a path is used as written. Both can be set in a project's file when the host has no environment variables (see [docs/core/settings.md](docs/core/settings.md#reference)).
- `sincpro_framework_log_level`: `INFO` or `DEBUG`. Resolved from `SINCPRO_FRAMEWORK_LOG_LEVEL`. Default: `INFO`, written as JSON lines; `DEBUG` is written for a console and logs every SQL statement and every execution. A service sets its own level through the environment, or through its own settings by inheriting `FrameworkSettings` ([docs/core/settings.md](docs/core/settings.md#reference)), which configures the log again when the level is among what it sets.
- `otlp_traces_sample_rate`: share of new traces to record, `0.0`-`1.0`. Resolved from `OTEL_TRACES_SAMPLER_ARG`. Default: `1.0`. An upstream sampling decision always wins over this ratio.
- `app_release`: deployed artifact and version, `artifact:version`. Resolved from `APP_RELEASE` — the standard on every Sincpro service. Feeds both the GlitchTip release and the OTel `service.name`.
- `otel_service_name`: names the artifact when `APP_RELEASE` carries only a version. Resolved from `OTEL_SERVICE_NAME`.
- `tenant`: GlitchTip `environment` and the `tenant` tag. Resolved from `TENANT`.
- `otel_metrics_exporter` / `otel_traces_exporter` / `otel_sdk_disabled`: OpenTelemetry's own switches, from `OTEL_METRICS_EXPORTER` (`otlp`, `prometheus`, `none`), `OTEL_TRACES_EXPORTER` (`none` builds no provider of the framework's) and `OTEL_SDK_DISABLED`. With no `OTEL_METRICS_EXPORTER`, metrics go to OpenTelemetry when a meter provider or an OTLP endpoint is configured, otherwise nowhere; `prometheus` requires `sincpro-framework[prometheus]` and serves `/metrics` ([docs/application_components/metrics.md](docs/application_components/metrics.md)).
- `sentry_dsn`: GlitchTip/Sentry DSN. Resolved from `SENTRY_PYTHON_DSN`. Default: `null` (error reporting disabled). Requires `sentry-sdk` (or `sincpro-framework[sentry]`). The framework uses an isolated client with `release=APP_RELEASE` and never calls `sentry_sdk.init()`. Odoo may capture the same error separately. A `ClientError` or a `DomainError` is not reported; use `BoundedContext.ignore_sentry_exceptions(...)` for other expected errors and `report_sentry_exceptions(...)` to bring one back.

Override the config file using another

```bash
export SINCPRO_FRAMEWORK_CONFIG_FILE=/path/to/your/config.yml
```

## 🧪 Tests & coverage

The `Makefile` is the single entry point — CI calls the same targets you run locally.

```bash
make test                 # the unit tests over 4 processes (WORKERS=8 for more) + coverage in the terminal + coverage.xml
make test-coverage        # the above + HTML report in htmlcov/
make test-coverage-open   # the above + opens htmlcov/index.html in the browser
make test_one t=tests/aio/test_async_bus.py   # a single file/test, verbose, no coverage
make clean-coverage       # remove .coverage, coverage.xml and htmlcov/
```

**A push runs the unit tests alone**: Python, in memory or on a SQLite file. The others run when somebody asks for
them, here or in the workflow *Integration tests* of GitHub — "Run workflow", on the branch that is chosen:

| Category | What it is | Here |
|---|---|---|
| `integration` | PostgreSQL, Redis and Memcached, started with Docker; services as processes; the newest pydantic | `make test-integration` |
| `load` | 25 000 records, timed; `SINCPRO_REALWORLD_ENTRIES` and `DATABASE_URL` apply | `make test-load` |
| `desktop` | The program of a customer: built, installed, updated and broken for real | `make test-desktop` |

Which test is of which one is written in one table, [`tests/categories.py`](tests/categories.py). A test that starts
a server or a process goes there.

`make test` fails when total coverage drops below `COVERAGE_MIN` (85% by default), so a
regression breaks the build instead of passing silently. CI measures it once, on Python 3.14.
Raise the floor as coverage grows, or override it for a single run:

```bash
make test COVERAGE_MIN=90
```

Coverage is measured over `sincpro_framework` with branch coverage enabled; the settings
live in `[tool.coverage.*]` in `pyproject.toml`. All generated artifacts
(`.coverage`, `coverage.xml`, `htmlcov/`) are git-ignored.

## 🧵 Python 3.14 & Free-Threading Notes

The [CI matrix](.github/workflows/02-check_code.yaml) covers Python 3.12, 3.13 and 3.14.
The matrix uses the regular interpreter builds. The original free-threading investigation
found differences in two places: native extensions can enable the GIL on import, and a
worker thread can inherit context depending on the interpreter build. The thread-context tests
exercise the regular builds' behavior. `ContextExecutor` and `in_context` capture context
explicitly for the work a caller submits. [Async callers](docs/core/async.md) · [Tests of a pool](tests/context/test_a_pool_of_the_project.py)

[License](LICENSE.md)
