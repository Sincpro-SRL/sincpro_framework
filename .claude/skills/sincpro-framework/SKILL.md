---
name: sincpro-framework
description: Program any bounded context with sincpro_framework (BoundedContext, Feature, ApplicationService, DataTransferObject). Use whenever you add a use case, a bounded context, a dependency, an aggregate, a repository, a Criteria query, a domain event, an entrypoint or observability to a Sincpro Python service (sincpro_mcp_odoo, sincpro_payments_sdk, sincpro_siat_soap, or a new one). It explains the framework's context, vocabulary and architecture, and the mistakes to avoid (such as registering use cases in entrypoints/). This is the router; read it first, then the layer skill it points at.
---

# sincpro-framework

The application layer of every Sincpro Python service: each bounded context is one `BoundedContext`,
each use case a `Feature` or an `ApplicationService`, routed by the DTO it answers. Without
configuring anything, every call gets a span, an error report on every unexpected
exception, and typed dependency injection.

This skill stands alone: it explains what the framework is, its vocabulary and the architecture of a
service, then routes to the layer skill. The framework repo also carries deep docs (`docs/…` in the
framework repo); they are not shipped with the package, and nothing here depends on them.

> These skills are of the revision of the framework they are in, and its tests check every import
> they give. The version a project installed may be older: when a name is missing, read the installed
> package and its lockfile before you upgrade.

## Read first: layers, components, decorators

```text
entrypoint              RestGateway, RpcGateway, McpGateway, a queue, a cron
application components  EntityReads · EntityEdits · EntityImports · EntityConversation · Interaction · Pipeline
use cases               Feature (atomic) · ApplicationService (orchestrates Features)
domain                  Entity, value objects, DomainEvent, the repository's port
```

A component is built in, answers many DTOs, and is configured — not rewritten. Each decorator
registers something and derives something; the framework repo's `docs/core/README.md` has the
table. Reading a project: its bounded contexts → a bus's dependencies → its components and use
cases (their decorators) → what it serves (`python -m sincpro_framework.entrypoints routes
app.http:api`) → what it tells (events, change notices, `store_context_in(..., notice_channel=)`).

## Context

`sincpro_framework` is the **application layer** of a service built with DDD and hexagonal
architecture. A service is one or more **bounded contexts**; each one owns a bus, its use cases,
its vocabulary and the adapters it talks through. The bus is the only door into a context: an
HTTP route, an MCP tool, a cron, a test and another context all execute the same DTO on it.

What it is not:

- **Not a web framework.** FastAPI, JSON-RPC, gRPC, MCP and queues are optional *wires* that read
  the bus (`sincpro-framework-entrypoints`). The domain never imports them.
- **Not an ORM.** Persistence is a port (`Repository`) with SQLAlchemy behind an optional extra
  (`sincpro-framework-persistence`).
- **Not a service locator.** Dependencies are registered once per context and injected as
  attributes; a use case never fetches the bus or a client from a global.
- **Not a place for transport logic.** No status codes, request objects or exception handlers in
  `services/` — errors are classified once by the framework.

## Abstractions

| Term | What it is | Kind | Import |
|---|---|---|---|
| `BoundedContext` | One bounded context, as an object: registers handlers by DTO, holds dependencies and is called, `billing(dto, Response)`. Its **bus** runs each call with span, error report and context. | class | `from sincpro_framework import BoundedContext` |
| Bounded context | A vocabulary with its own lifecycle: a folder with its own `BoundedContext`, `infrastructure/` and `services/`. | convention | — |
| `Feature` | One atomic use case. `@billing.feature(Command)` on a class with `execute(self, dto)`. Talks to adapters and domain. | base class | `from sincpro_framework import Feature` |
| `ApplicationService` | Composes two or more Features of the **same** bus that succeed or fail together, through `self.feature_bus`. `@billing.app_service(Command)`. | base class | `from sincpro_framework import ApplicationService` |
| `DataTransferObject` | Pydantic model for every value a project declares: Commands, Queries, Responses, messages, settings and their items. A `@dataclass` is for an entity, a domain event, an object holding live ones (session, lock, function, class) or a list shared with who gave it. | base class | `from sincpro_framework import DataTransferObject` |
| `ImmutableDataTransferObject` | A DTO that never changes: equal by its values, a dictionary's key; `model_copy(update={…})` answers another. Never pass `frozen=True` to a class. | base class | `from sincpro_framework import ImmutableDataTransferObject` |
| Command / Response naming | `Command<VerbNoun>` in, `Response<VerbNoun>` out. Sincpro convention; the framework routes by class and never requires the prefix. | convention | — |
| `Query` | DTO for a read: carries `criteria: Criteria`. Answered with `ResponsePaginatedQuery`. | base class | `from sincpro_framework.ddd import Query, ResponsePaginatedQuery` |
| `DependencyContextType` | Per-context typing mixin declaring each injected attribute (`token_adapter: TokenAdapter`). Never instantiated; mixed into the context's `Feature`/`ApplicationService` bases. | convention | defined in `infrastructure/dependencies.py` |
| Dependencies registry | `billing.add_dependency("name", instance)` → `self.name` inside a handler, `billing.deps.name` outside. Registering a name twice raises. | method | on `BoundedContext` |
| `feature_bus` / `app_service_bus` | The two halves of the root bus. `self.feature_bus` is injected into every ApplicationService and executes **Features only**; `app_service_bus` is internal and never injected — an ApplicationService cannot call another one. | attribute | `from sincpro_framework.bus import FeatureBus` (typing only) |
| `Entity` / aggregate | `@dataclass` with `id`, `created_at`, `updated_at`. The aggregate is the Entity a `Repository` reads and writes as one unit. Not a DTO. | base class | `from sincpro_framework.ddd import Entity` |
| `IRepository` | The read/write aggregate port. `Analyzes`, `WritesInBulk` and `Transacts` are separate capabilities; the SQL adapter is `orm.Repository`. | port | `from sincpro_framework.ddd import IRepository` |
| `AggregateRepository[T]` | Typed view of one aggregate over a repository; `get(id)`, `search(criteria)`, `save(aggregate)`. SQL-specific view: `orm.DatabaseAggregateRepository[T]`. | adapter view | `from sincpro_framework.ddd import AggregateRepository` |
| `DomainEvent` | A fact that happened. An `Entity` subclass with correlation/causation ids, recorded on an aggregate (`record`) and drained (`pull_events`). | base class | `from sincpro_framework.ddd import DomainEvent` |
| `ClientError` / `DomainError` / `ServiceUnavailableError` + `failure_kind` | The base says who caused an expected error (the caller, a business rule, a dependency); a subclass declares `failure_kind = FailureKind.NOT_FOUND` (…) and every wire maps it to its code. | exception | `from sincpro_framework.ddd import exceptions` → `exceptions.DomainError`; `from sincpro_framework import exceptions` → `exceptions.FailureKind` |
| Adapter | A class in `adapters/` that wraps an external system or a replaceable mechanism, registered as a dependency. | convention | — |
| Port | A `typing.Protocol` the use cases call (a Feature, an ApplicationService or the domain), in `domain/`, when there are 2+ implementations or a test double is a real consumer. A contract only an adapter calls — the one a facade holds its implementations by — lives in that adapter's folder, not in `domain/`. | convention | `from typing import Protocol` |
| Gateway / entrypoint | A wire that reads one or more buses and publishes their use cases (REST, JSON-RPC, gRPC, MCP, queue). Built in `entrypoints/`; never registers a use case. | class | `from sincpro_framework.entrypoints import RestGateway, RpcGateway, GrpcGateway, McpGateway, QueueGateway` |
| Exposure decorators | `@rest.get(...)`, `@rest.resource("/orders")` (a component at one base), `@rpc()`, `@grpc()`, `@mcp()`, `@queue(...)`, `@internal` on the existing handler in `services/` — or a route on one DTO. Import no transport library. | decorator | `from sincpro_framework.entrypoints import rest, rpc, grpc, mcp, queue, internal` |

## Architecture

### Layers and dependency direction

| Layer | Holds | May import |
|---|---|---|
| `domain/` | DTOs shared by several use cases, aggregates, value objects, ports (`Protocol`) the use cases call, pure rules, policy constants | its own `domain/`, a lower context's `domain/`, `sincpro_framework.ddd` |
| `adapters/` | One class per external system or replaceable mechanism (client, repository impl, classifier) | `domain/`; never another adapter |
| `services/` | One file per use case: DTOs + `@billing.feature`/`@billing.app_service` handler — **only that**: no module-level function, no helper module shared by use cases | `domain/`, the context package (for `bounded_context`, `Feature`), other services' **DTOs only** |
| `settings.py` (context root) | The context's settings shape and its object, built at `<pkg>.<ctx>` | `common/settings.py`, the framework |
| `infrastructure/` | Wiring: `framework.py`, `dependencies.py`, tables, logger | everything inside the context |
| `entrypoints/` | Gateways and, at most, hand-written routes that translate and call the bus | the buses and their DTOs; nothing imports `entrypoints/` |

The framework's own modules are built the same way, and each exports only its domain and its
entrypoints. An adapter of the framework is imported from its file, in `infrastructure/`, by whoever
chooses it (`from sincpro_framework.data_layer.store.adapters.redis import RedisKeyValue`); a service of
the framework is never imported.

Dependencies point inward: `entrypoints → bus → services → domain`, with `adapters` implementing
what `domain` declares and `infrastructure` choosing which adapter each context gets. Contexts form
an acyclic graph; `common/` is the foundation and imports no sibling context.
`sincpro_framework.test_environment.unit.layer_violations("my_service")` checks these rules in a test.

### Canonical tree of a multi-context service

```
my_service/
  exceptions.py  conf/my_service.yml    # process-wide, no domain; the one settings document
  domains/
    common/                              # shared kernel (bus optional)
      settings.py                        # SharedSettings: what every context inherits
      domain/  adapters/  infrastructure/  services/  __init__.py
    billing/
      settings.py                        # BillingSettings(SharedSettings) + its object
      __init__.py                        # billing = config_billing_framework(...); then services
      infrastructure/framework.py        # typed Feature / ApplicationService bases
      infrastructure/dependencies.py     # BillingDependencyContextType + register_dependencies
      infrastructure/tables.py           # tables + Active Record bindings (when it persists)
      infrastructure/hooks.py            # repository hooks it collects (when it has hooks)
      infrastructure/access.py           # register_access(): row + field access (when guarded)
      services/__init__.py               # imports every use-case module
      services/issue_invoice.py          # CommandIssueInvoice + ResponseIssueInvoice + IssueInvoice
      domain/invoice.py                  # only when there is vocabulary
      adapters/tax_authority.py          # only when it talks to its own system
  entrypoints/                           # optional: one process exposing the buses
    http/app.py                          # RestGateway({...}).app()
    mcp_server.py
```

Variants (`apps/<ctx>/`, one context at the package root) and where a new file goes:
[references/module-structure.md](references/module-structure.md). What may cross a context
boundary and what earns a place in `common/`:
[references/context-boundaries.md](references/context-boundaries.md).

### Bootstrap order (load-bearing)

1. **Bus instance** — `billing = config_billing_framework("billing")` in the context `__init__.py`
   (creates `BoundedContext`, registers dependencies).
2. **`from . import services`** — decorators register against that instance at import time.
3. **Things that need the handlers** — `auth.on(billing)`, interceptors, error handlers,
   `ignore_sentry_exceptions(...)`.
4. **Gateways last** — adding a bus to a gateway builds it (so does its first execution), and a
   wiring error surfaces there; a registration after that answers from the next execution.

Full skeleton: [references/bootstrap.md](references/bootstrap.md).

### How a call flows

```
HTTP / MCP / RPC / cron / test / another context
        │  Command DTO
        ▼
  gateway (entrypoints/)  ── auth, Idempotency-Key header → context, failure kind → status
        │  billing(Command, Response)
        ▼
  BoundedContext ── its bus: context, interceptors, span, error report
        ├── FeatureBus ──────────► Feature.execute(dto)        (@idempotency.once wraps it here)
        └── ApplicationServiceBus ► ApplicationService.execute(dto)
                                         └─ self.feature_bus(ChildCommand, ChildResponse) → Feature
        ▼
  self.<adapter> (injected) ──► repository / external API / mechanism
        ▼
  Response DTO back up the same path
```

## The non-negotiables

1. **Every use case is a `Feature` or an `ApplicationService` on its context's bus.** Never a
   homemade registry, a class with `run()`, or a function that takes the bus as an argument.
2. **Reuse a use case by executing its DTO on the injected bus.** From another service import only
   its DTOs; never a function, a factory or the handler class.
3. **`domain/` is vocabulary and pure rules, and every rule lives on the type it constrains.** A
   function there that takes an adapter is I/O wearing a domain name; shared I/O is an adapter
   registered in `dependencies.py`. A pure rule is a method of its model — never a module-level
   `def` (see [references/hard-rules.md](references/hard-rules.md)).
4. **Inject named components (classes) in `infrastructure/dependencies.py`.** Never a `lambda`.
5. **One bus per bounded context**, created *before* `services/` is imported.
6. **`self` holds only injected dependencies.** One handler instance serves every call on every
   thread; request data lives in locals. `self.context` is per call.
7. **`entrypoints/` never registers a use case or creates a bus.** It builds gateways.
8. **Handlers inherit the context's own bases.** `framework.py` wraps `Feature` and
   `ApplicationService` (and `Hook` when there are hooks) with the context's
   `DependencyContextType`; every handler imports `Feature` from its context, never from
   `sincpro_framework`.

Reasoning and review checklist: [references/hard-rules.md](references/hard-rules.md).

## Mistakes an agent makes

Silent ones first: the top rows work in a demo and fail in production without raising anything.

| Mistake | Why it hurts | Do this instead |
|---|---|---|
| Registering a Feature/ApplicationService or a `BoundedContext` inside `entrypoints/` to get a route | A second surface: MCP, RPC and tests never see it, and it exists only if that module was imported | Decorate the existing handler in `services/` with `@rest.post(...)`/`@mcp()`; `entrypoints/` only builds the gateway (`sincpro-framework-entrypoints`) |
| Writing `@app.exception_handler(...)` or catching to build a JSON error | Two classifications drift; the gateway's RFC 9457 problems, logging and Sentry rules are bypassed | Subclass `DomainError`, declare `failure_kind`; raise it from the Feature |
| Calling `Feature().execute(dto)` or `handler.execute(...)` directly, in code or tests | No span, no Sentry event, no context, no interceptors, no auth; dependencies are missing | `billing(Command(...), Response)`; `self.feature_bus(...)` inside an ApplicationService |
| Importing a Feature class (or a helper function) from another service | Bypasses the bus: no span, no error report, no interceptors | Import that use case's DTOs and execute them on the bus |
| A function `def x(feature_bus, ...)` or `def x(client, ...)` exported from `services/` or `domain/` | Hidden dispatcher; orchestration nobody traces | Execute the Command; shared I/O is an adapter |
| A module-level `def` (or a helper module) in `services/` that two use cases share — `def chosen_dues(repository, selection)` | Outside the bus: no span, no context, no interceptor, an untyped dependency; the rule it holds has no owner, and the next use case copies it | Only Features and ApplicationServices live in `services/`. A rule over what was read → a method on the domain model (`selection.pending_of(read)`), the read stays in each handler; logic of one handler → its own method; shared I/O → an adapter; a whole step reused → a Feature an ApplicationService composes |
| Writing request data to `self` in `execute` | Concurrent calls read each other's data | Locals; pass values as arguments |
| `class X(sincpro_framework.Feature)` in `services/`, or `Feature[Command, Response]` with two parameters | No typed dependencies — `self.<dep>` without autocomplete, a rename missed; two parameters is a `TypeError` | Inherit the context's `Feature` from `framework.py`; type `self.context` with all three parameters or none |
| Registering after the first execution or after a gateway was built, expecting the error at startup | The registration answers from the next execution, and its wiring error waits for it | Follow the bootstrap order above; `billing.build_root_bus()` after installing modules |
| An ApplicationService calling another ApplicationService | `feature_bus` only knows Features: `UnknownDTOToExecute` at runtime | Compose Features; or make the outer use case the only ApplicationService |
| Swallowing an exception in an error handler that only logs | The handler's return becomes the answer: `None` | Re-raise to delegate (`sincpro-framework-core`) |
| Reaching into another context's `services/` or adapters instead of its bus | Couples to internals; the context cannot be extracted as a service | `add_dependency("common", common)` and `self.common(Command(...), Response)` |
| A module-level `def` in `domain/` (`check_tenant_id(...)`, `parse_address(...)`, `entry_of(event)`) | Nobody can tell which model owns the rule; the next service re-implements it with a twist | A method on the model: `Tenant.check_id(...)` (`@staticmethod`), `HostAddress.parse(...)` (`@classmethod`), `invoice.post()` (instance) |
| Two aggregates in one `domain/` file | Files stop naming concepts; imports and reviews get tangled | One aggregate per file, named after it (`tenant.py`, `user.py`) |
| Empty `domain/`/`adapters/` folders, `utils/`, `helpers/`, `use_cases/` | Noise the next agent copies | Create a folder only when something goes in it |

## The one decision: what artifact is this?

Ask in order. Stop at the first yes.

1. **Pure vocabulary / rule, no I/O?** → in `domain/` (or `common/domain/` when two contexts need
   it and neither owns it), **on the type it constrains**: a method of the entity, aggregate or
   value object (`@staticmethod` for a validation, `@classmethod` for a factory), or a new value
   object when several fields travel together. Never a loose module-level function.
2. **I/O against an external system, or a replaceable mechanism?** → named adapter in `adapters/`,
   registered in `dependencies.py`; typed against a port when a double is a real consumer.
3. **One atomic operation?** → `Feature`: one file in `services/` with the Command, the Response,
   `@billing.feature(Command)` and `class VerbNoun(Feature)`.
4. **Two or more use cases that must succeed or fail together?** → `ApplicationService`, executing
   child Commands on `self.feature_bus`.
5. **A whole new vocabulary with its own lifecycle?** → new bounded context (own bus).
6. **A new way to reach existing use cases (route, tool, consumer)?** → exposure decorator on the
   handler + a gateway in `entrypoints/` — never a new use case.

Anything that fits none of these: stop and ask. Do not invent a fourth kind of service.

## Where each layer lives

| I want to… | Read |
|---|---|
| Know where a file goes, pick the repo variant | [references/module-structure.md](references/module-structure.md) |
| Decide a cross-context import, `common/`, domain vs adapters | [references/context-boundaries.md](references/context-boundaries.md) |
| The context, the memory of what is running: what is known of a call (`use_context()`, levels, threads, providers, propagation) and where everything that outlives it is saved (`store_context_in`: cache, drafts, sessions, leases…) | `sincpro-framework-context` |
| Interceptors, `replaces=`, error handlers, opening `billing.context` | `sincpro-framework-core` |
| Show what a write would do before it runs (`DryRunnable`, `preview`, `Preview`) | `sincpro-framework-core` |
| Aggregate, table, repository, unit of work, hooks, mixins | `sincpro-framework-persistence` |
| Filter, order, page, count, aggregate, relations | `sincpro-framework-criteria` |
| Domain events, publishing on commit, forwarding, event sourcing, brokers | `sincpro-framework-domain-events` |
| Cache a function or a Query's answer (`billing.cache`), idempotency (`billing.idempotency`) | `sincpro-framework-caching` |
| Traces, errors, logs, metrics | `sincpro-framework-observability` |
| Configuration, secrets, environment | `sincpro-framework-settings` |
| REST / RPC / gRPC / MCP / queue, context map | `sincpro-framework-entrypoints` |
| A program on the customer's own machine: its installer, its updates, its data, its window | `sincpro-framework-desktop` |
| Permissions, identity, providers | `sincpro-framework-auth` |
| Several customers/companies in one service, data filtered by tenant, work per tenant, a global query filter | `sincpro-framework-tenancy` |
| Crons, a process and its loops, migrations | `sincpro-framework-operations` |
| DataFrames, runtime use cases, workflows | `sincpro-framework-analytics` |
| Add fields to an entity you do not own: a module's extension, `Consolidated`, `CONTRACT`, `ExtensionContract` | `sincpro-framework-extensions` |
| Test a use case with a doubled adapter | [references/testing.md](references/testing.md) |
| Test the real application: end to end, a browser, several services, staging | `sincpro-framework-testing` |
| Everything, one line each | [references/capability-map.md](references/capability-map.md) |

## Verify before calling it done

```bash
make format          # black + isort (isort does not reorder __init__.py)
make test            # the use case is exercised through its bus with doubled adapters
make verify-format   # the gate
```

Run `pyright` too when the project uses it.

## References

- [references/hard-rules.md](references/hard-rules.md) — the non-negotiables, with the incident each prevents
- [references/bootstrap.md](references/bootstrap.md) — the skeleton, import order, and `DependencyContextType`
- [references/module-structure.md](references/module-structure.md) — folder layout, repo variants, where a new file goes
- [references/context-boundaries.md](references/context-boundaries.md) — dependency direction, `common/`, domain vs adapters
- [references/testing.md](references/testing.md) — testing through the bus, doubles, architecture checks
- [references/capability-map.md](references/capability-map.md) — one line per capability and its owner
