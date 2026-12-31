---
name: sincpro-framework-context
description: The context of a sincpro_framework service, the memory of what is running — what is known of a call (use_context() from anywhere, billing.context(...), self.context, ContextLevel, set vs mapping writes, context_provider, context_schema, requires_context, Secret) and where everything that outlives it is saved (store_context_in, StoreSection — cache, idempotency, drafts, sessions, interactions, pipelines, notices, leases, circuits, rate limits, auth, objects; InMemoryContexts, KeyValueContexts over Redis; root.share). Also threads (ContextExecutor, ContextThread, in_context), propagation (inject/extract, baggage, sincpro-context) and the execution identity (execution_id, causation_id, correlation_id). Use whenever a task reads or passes tenant/user/lang/correlation, hands work to a thread, derives credentials per tenant, chooses the store of a service or of a section, stores a session, a flow or a form's draft, shares settings across replicas, or carries context to another service, a broker or the frontend.
---

# sincpro-framework-context

The context is **the memory of what is running**. It has two halves, and one object reaches both:

- **What is known** — who a call acts for, for which tenant, in which language, in which flow, and
  anything a project adds (a token, an environment, the number of a company). A tree of values that every
  Feature, ApplicationService, hook, interceptor and adapter reads with `use_context()`, without a
  parameter; it crosses threads, buses, services and brokers.
- **What is saved** — the store of the runtime. Cache, idempotency, drafts, sessions, interactions,
  pipeline runs, notices, leases, circuits, rate limits, what auth stores and object publications ask
  the context where they go (`StoreSection`, twelve) and whose they are (`Owner`, read from the first
  half). `store_context_in(...)` moves them all in one line; with nothing said, this process's memory.

## Context

- **Solves:** metadata every use case needs and no DTO should carry; per-tenant credentials derived
  once instead of rebuilt at every call site; a flow followed across services by one id; every component
  that saves something configured in one place, with the right owner; defaults shared by every replica.
- **Is not:** a place for business data (that is a DTO or an aggregate), or a way to pass results between
  use cases (an answer is a Response). A cached answer or a draft is not a *key* of it: it lives in its
  store and is read with its own component (`billing.cache`, `use_context().drafts()`).
- **Do not put in it:** records, connections, an Odoo `env` — they cannot travel. Register them as
  dependencies (`add_dependency`) and put their key (`nit_id`) in the context.

## Abstractions

| Term | What it is | Kind | Import |
|---|---|---|---|
| `use_context(level=None)` | The context in play, from anywhere — a `dict` of what its node sees; with a level, that level's node or `None` | function | `from sincpro_framework.context import use_context` |
| `Context` | That object: `dict` reads, navigation (`.level`, `.parent`, `.root`, `.bus`, `.entrypoint`, `.application`, `.feature`, `.hook`, `.at(level)`, `.own`, `.origin(key)`, `.lineage()`, `.execution`, `.cancelled` — the caller of an async door stopped waiting), writes (`[]=` / `.set`), `.scoped(...)`, what is saved (`.drafts()`, `.sessions()`, `.leases()`, `.notices()`, `.store(section=)`), `.flow()` (what crosses a process), `.to_client()`, `.share` (root only) | DTO | `sincpro_framework.context` |
| `ContextLevel` | `GLOBAL · ROOT · BUS · ENTRYPOINT · APPLICATION · FEATURE · HOOK · SCOPE` | setting (StrEnum) | `sincpro_framework.context` |
| `EntrypointKind` | `DIRECT · REST · RPC · GRPC · MCP · QUEUE · CRON · REMOTE` — which entrance opened the flow | setting (StrEnum) | `sincpro_framework.context` |
| `Origin` | `(level, label, execution_id)` — who said a value | DTO | `sincpro_framework.context` |
| `billing.context(values, global_scope, kind)` | Opens a scope of the bus for a `with` block (the first of a flow is its ENTRYPOINT); `global_scope=True` writes the bus's own node | function | method of `BoundedContext` |
| `self.context` | The same `Context`, in a handler | DTO | attribute of `Feature` / `ApplicationService` |
| `billing.current_context()` | The same `Context`, read-only | function | method of `BoundedContext` |
| `ContextExecutor` / `ContextThread` / `in_context(fn)` | A pool, a thread, a wrapped function that start in the submitter's context | adapter | `sincpro_framework.context` |
| `billing.context_provider(needs, gives)` | A function that derives keys when an execution opens and lacks them — once per scope | decorator | method of `BoundedContext` |
| `billing.context_schema(TypedDict or DTO)` | Validates and types the keys it names when a scope opens | function | method of `BoundedContext` |
| `requires_context(*keys)` | Declares keys a use case cannot run without; `ContextRequired` before the handler when missing | decorator | `sincpro_framework.context` |
| `ContextRequired` | Raised for a declared key that is missing | exception | `sincpro_framework.exceptions` |
| `Secret` | pydantic's: masked in its `repr`, travels as the value it holds, `.get_secret_value()` where it is used | DTO | `from pydantic import Secret` |
| `ContextStore` | The one port of the context: `save(key, values, ttl)`, `load(key)`, `delete(key)`, `version(key)`, and its entries — `save_entry` / `get_entry` / `delete_entry` / `list_entries(folder)` / `read_entries(folder)`, versioned (`EntryConflict`), each with a TTL (`entry_ttl`) — where drafts and pipeline runs are stored | port | `sincpro_framework.context` |
| `Drafts` | `use_context().drafts(by=...)`: what a form stores between requests, by user (default), session or any keys of the context, in the context's store; `save` / `read` / `discard`, `DraftConflict`. Stored under `SINCPRO_ENTITY_DRAFT_CONTEXT`, an owner always shaped `tenant_id=…,tenant_ids=…,user_id=…` (values encoded, empty when the context says nothing) and the subject: one draft for the desktop, the browser and the phone of a user. Refuses none | class | `sincpro_framework.context.services.drafts` |
| `use_context().notices()` | `ChangeNotices`: positions stored where the context is stored, woken by the `NoticeChannel` named in `store_context_in(store, notice_channel=RedisNoticeChannel(...) / PostgresNoticeChannel(...))` — none: this process's memory, other replicas read every second; `notify(topic, position)`, `positions(topics)`; heard on `GET /changes` | function | `sincpro_framework.context` |
| `use_context().leases()` | The `Leases` stored where the context is stored — memory, or the `KeyValueStore` of `KeyValueContexts`, shared by replicas | function | `sincpro_framework.context` |
| `PipelineRuns.of(by=...)` | The runs of a `Pipeline`: entries of the context's store under `SINCPRO_PIPELINE_CONTEXT`, by the same owner rule as a draft; `read` / `find(pipeline)` / `save`, `EntryConflict` | classmethod | `sincpro_framework.plugins.pipelines` |
| `InMemoryContexts` / `KeyValueContexts(store, codec)` | One process / every replica over any `KeyValueStore` (Redis, Valkey, Memcached) | adapter | `sincpro_framework.context.adapters.stores` |
| `PlainCodec` / `TypedCodec(schema)` / `PickleCodec` | How a store writes a context: any language / types back / anything picklable | adapter | `sincpro_framework.context.adapters.codecs` |
| `billing.store_context_in(store, ttl=, every=, notice_channel=, **sections)` | The bounded context's own store (its own Redis): its level (`bus:<name>`, read by every pod), the nodes of an execution that hands its context on, its caches, idempotency, drafts, runs, leases — never the process or the global; a section named (`cache=`, `interactions=`, …) goes on its own store | function | method of `BoundedContext` |
| `StoreSection` + `store_context_in(store, notice_channel=, cache=, idempotency=, drafts=, sessions=, interactions=, pipelines=, notices=, leases=, circuits=, rate_limits=, auth=, objects=)` | What a component saves beside the context, each a section a project puts on a store of its own (a `KeyValueStore`, or a `ContextStore` with its own `entry_ttl`); a section not named stays on the one store. Resolved nearest first: the bus's section → the bus's store → the process's section → the process's store → memory. `billing.store(section)`, `use_context().store(section=…)` | StrEnum + options | `sincpro_framework.context` |
| `ContextLevel.GLOBAL` | Above every process: what every service that set the same process store (`store_context_in`) shares — `use_context().at(ContextLevel.GLOBAL)` | enum member | `sincpro_framework.context` |
| `use_context().sessions(idle_for=30 d, at_most=None, namespace=)` → `Sessions` | A sign-in that lasts while used: `.open(values)` → `Session(id, values, opened_at, expires_at)`, `.get(id)` (slides the expiry with `touch`), `.save(id, values)`, `.take(id)` (a code used once), `.close(id)`; `idle_for=None` until closed; on the context's KeyValueStore under `session:<namespace>:<id>`; raises `StoreUnavailable` while the store is down | facade | `sincpro_framework.context` / `sincpro_framework.context.services.sessions` |
| `fresh_context(store=None)` | A process level and store of its own per test — caches, idempotency, drafts, sessions never leak between tests | test helper | `sincpro_framework.test_environment.unit` |
| `context_propagation.inject(context=None)` / `context_propagation.extract(headers)` | The flow as text headers and back — never the global, the process or a bounded context's level: `baggage`, `sincpro-context`, `x-correlation-id`/`x-causation-id`/`x-execution-id`, `x-context-node` | facade | `sincpro_framework.context` |
| `Execution` / `use_context().execution` | `execution_id`, `causation_id`, `correlation_id`, `use_case`, `bounded_context`, `level`, `started_at` | DTO / function | `sincpro_framework.context` |
| `Chain.after(cause, correlation, own)` | `(causation_id, correlation_id)` of something caused — the one rule an execution and `DomainEvent.caused_by` share | DTO | `sincpro_framework.context` |
| `Owner.of(context, by)` / `Owner.BY_TENANT` / `Owner.BY_TENANT_AND_USER` | Whose something saved is (a draft, a pipeline run, a cached answer): the keys of `by` with what the context says, encoded | DTO | `sincpro_framework.context` |
| `billing.execution_ids(fn)` | Mint execution ids with another generator (ULID, UUID v4) | function | method of `BoundedContext` |
| `carrying(values, kind)` | Opens a flow for code that is not a bus call (a cron tick, a poll tick) | function | `sincpro_framework.context` |
| `ContextKey` | The keys the framework reads: `USER_ID`, `TENANT_ID`, `TENANT_IDS`, `EXECUTION_ID`, `CAUSATION_ID`, `CORRELATION_ID`, `LANG` (the call's language), `PREFERRED_LANGS` (what `Accept-Language` prefers; the first is `LANG` when nothing set it — a provider that gives `LANG` wins) — a member is its text (`"user_id"`) | setting (StrEnum) | `sincpro_framework.context` |

Look-alikes: `context[key] = v` (the scope of the call — siblings see it) ≠ `context.set(key, v)` (this
node — only what it runs). `billing.context(...)` **opens** a scope; `use_context()` / `self.context`
**read** it. A store (`ContextStore`) ≠ a cache (`caching`). `inject`/`extract` (text headers) ≠
`remote_execution` (the flow packed with its types, same codebase). A thread-pool slot and
`BackgroundQueue`'s child are not `sincpro_framework.entrypoints.Process` (the program that stays
up and runs loops — `sincpro-framework-operations`).

## Architecture

**In the framework** (`sincpro_framework/context/`, standard library + pydantic, no extra):

```text
domain/          level.py (ContextLevel, EntrypointKind, Origin) · node.py (ContextNode, Values — copy-on-write;
                 ContextBus and ContextSharing, what a node reads of its bus) · execution.py (Execution,
                 Chain, CHAIN_KEYS) · travel.py (Travel, what of a context crosses a process)
                 keys.py (ContextKey, CONTEXT_NODE) · owner.py (Owner) · providers.py (ContextProvider)
                 store.py (ContextStore, StoreSection, Entry) · codec.py (ContextCodec)
                 drafts.py (Draft) · sessions.py (Session) · exceptions.py
infrastructure/  tree.py (the node in play: a ContextVar; ROOT) · closed_scopes.py (what closed scopes said)
                 shared.py (root shared by replicas) · distributed.py (nodes saved in a store)
                 outage.py (what goes on when the store does not answer)
                 travel.py (travelling, what stays warned about once per key)
adapters/        stores.py (InMemoryContexts, KeyValueContexts) · entries.py · codecs.py
                 propagation.py (headers/extract, the identity and node headers)
services/        executions.py (opened_execution, current_execution, handed_on, chain_for)
                 nodes.py (entered_child, shared, live_context, hidden_keys)
                 propagation.py (inject: handed on, then written as headers)
                 providers.py (prepare) · drafts.py (Drafts) · sessions.py (Sessions)
entrypoint/      facade.py (Context, use_context, carrying) · resolution.py (store_context_in,
                 current_store) · providers.py (requires_context) · threads.py (ContextExecutor,
                 ContextThread, in_context) · bus.py (FrameworkContext) · bus_context.py
                 (BusContextMixin) · bus_store.py (BusStoreMixin: `billing.store()`) · executions.py,
                 scopes.py, propagation.py (the facades other packages of the framework call)
```

The package imports no bus: a handler's `self.context` asks the bus it is bound to.

**The tree:**

```text
GLOBAL       only with store_context_in(store): shared by every service that set the process's store
ROOT         the process: defaults, flags, settings under their type, a store — on the process's store
 └─ BUS       what a bounded context publishes (global_scope=True) — every pod of it reads it on its store
     └─ ENTRYPOINT   what the entrance knew + its EntrypointKind (opened by REST/RPC/gRPC/MCP/queue/cron/remote, or DIRECT)
         └─ APPLICATION / FEATURE   each execution, a node of its own, with its Execution
             └─ HOOK                each run of a repository's hook
             SCOPE                  a with-block, anywhere
```

Reading walks up; the nearest node wins. `contextvars` holds which node is current per thread and
task; nodes are immutable mappings replaced whole (copy-on-write), so threads never tear them.

**In a consumer service:**

```text
domains/<ctx>/infrastructure/framework.py    billing = BoundedContext(...); billing.context_schema(MyContext)
domains/<ctx>/infrastructure/context.py      @billing.context_provider(...) functions; billing.store_context_in(...)
domains/<ctx>/services/*.py                  read self.context / use_context(); @requires_context where a key is vital
domains/<ctx>/adapters/*.py                  read use_context() (tenant, credentials) — never write
entrypoints/*                                gateways open the ENTRYPOINT themselves; a cron or a poll uses carrying(...)
```

## Mistakes an agent makes

- **Holding a `Context` across a change.** It is the context *when it was asked for*. Call
  `use_context()` / `self.context` again after a `set`, a scope or a provider changed it.
- **`context.set` expecting a sibling to see it.** `set` reaches what this node runs. For every
  execution of the call write `context[key] = value`; for the whole flow `context.entrypoint.set`.
- **Writing outside every scope.** It writes the process (ROOT), with a warning. Open
  `billing.context(...)` or `use_context().scoped(...)` first.
- **A bare `ThreadPoolExecutor` / `threading.Thread`.** Workers start with no context on the
  default build. Use `ContextExecutor`, `ContextThread` or `in_context(fn)`.
- **Objects in the context to "pass them along".** A record, an `env`, a client cannot travel and is
  dropped from every header with a warning. Put the id in the context and the object in a dependency;
  derive what is needed with a `context_provider`.
- **Rebuilding credentials at every call site.** Register one `context_provider(needs=["nit_id"],
  gives=["TOKEN", "SIAT_ENV"])` and open `bus.context({"nit_id": ...})`.
- **A missing tenant falling back silently.** Declare `@requires_context("TOKEN")` on the use case
  that must never run under a default; nothing else is checked.
- **A secret as a plain string.** Wrap it: `Secret(token)` — its `repr` is masked by pydantic; it
  travels like any value (as its value in headers and `to_client()`): the framework filters nothing.
- **Expecting another service to see the context without a store.** Sharing is explicit: each bus
  that shares calls `billing.store_context_in(store)` with the same store. Without it only what travelled
  in the call or the message is there.
- **Passing values along to share them.** The flow travels by itself — as the headers' snapshot,
  and by `x-context-node` live from a store both sides read. Don't copy values into the DTO for that.
- **Expecting the process, the global or a bounded context's level to reach another service.** Only
  the flow crosses (entrypoint down): each side reads its own owned levels. A value the other side
  needs goes on the flow — `billing.context({...})` at the entrance or `use_context().set(...)` in the
  use case.
- **A large value in the context.** A draft, a cached answer, a list of thousands: save it in a store
  and put its id in the context. Past 4 KB the headers are warned about (gRPC and proxies refuse
  8 KiB).
- **`"user.id"` / `"tenant"`.** The framework does not read them — write `ContextKey.USER_ID` /
  `ContextKey.TENANT_ID`. Use `ContextKey.TENANT_IDS` (a list) for an execution acting across tenants.
- **Saving a context by name to resume it elsewhere.** There is no such API: every event, queue
  message, remote call and frontend answer carries the context, and the entrance opens with it. Set
  the store once — `store_context_in(store)` for the process (the same as
  `use_context().root.set(ContextStore, KeyValueContexts(store))`), `billing.store_context_in(store)` for
  one bus. The same store holds, on its `key_value_store()`, the leases, circuit breakers and every bus's
  `billing.cache` / `billing.idempotency` (`sincpro-framework-caching`) — a cache is never a context entry.
- **Expecting `billing.current_context()` to be writable.** It is read-only by contract.

## The rule that shapes everything

**One object, wherever it is reached; the nearest node wins.** Open scopes where the information is
known (an entrance, a block), read it where it is needed, and never pass it as a parameter.

```python
from pydantic import Secret

from sincpro_framework import Feature, BoundedContext
from sincpro_framework.context import requires_context

siat = BoundedContext("siat")
siat.context_schema(SIATContext)                      # SIAT_ENV=2 arrives SIATEnvironment.TEST


@siat.context_provider(needs=["nit_id"], gives=["TOKEN", "SIAT_ENV"])
def credentials(context):
    nit = nits.get(context["nit_id"])                 # a dependency, not a context value
    return {"TOKEN": Secret(nit.token), "SIAT_ENV": nit.environment}


@siat.feature(CommandSendInvoice)
@requires_context("TOKEN", "SIAT_ENV")
class SendInvoice(Feature):
    def execute(self, dto: CommandSendInvoice) -> ResponseSent:
        token = self.context["TOKEN"].get_secret_value()
        ...


with siat.context({"nit_id": nit.id}):                # the caller says which tenant, nothing else
    siat(CommandSendInvoice(...))
```

## The rules that matter

- **Open, don't pass.** `billing.context({...})` at the edge; handlers and adapters read
  `self.context` / `use_context()`.
- **Two writes.** `context[key] = value` → the scope of the call. `context.set(key, value)` → this
  node only. `entrypoint.set` / `root.set` → said on purpose.
- **Levels by name** when it matters: `use_context(ContextLevel.ENTRYPOINT)["user_id"]` is who asked, even
  if a lower level changed it; `context.origin(key)` says who changed it.
- **Values under their type** — settings, clients, a store: `root.set(SiatSettings, settings)`,
  `use_context()[SiatSettings]`. Only text keys travel.
- **Threads:** `ContextExecutor` / `ContextThread` / `in_context`. `asyncio` needs nothing.
- **One store, sections apart when one grows** — `store_context_in(redis, cache=memcached, interactions=database_kv)`; never a store wired by hand inside a component.
- **The store holds everything that outlives a call** — the twelve sections — each owned by exactly the
  keys it names (`by=`, `owned_by`):
  `()` is nobody's, shared by every caller. `KeyValueContexts` over Redis for replicas;
  `TypedCodec(schema)` to get the types back in the same codebase.
- **The process across replicas:** `use_context().root.share(store, "process:<service>", every=timedelta(seconds=5))` —
  read locally, re-read when the version moved.
- **Across services — only the flow crosses:** the global, the process and a bounded context's level
  have an owner and are read where they live; the flow (entrypoint → application → feature → scope)
  crosses. Buses in one process share the tree; `remote_execution` sends the caller's flow; brokers
  and HTTP/gRPC use `inject`/`extract` (`baggage` + `sincpro-context` + identity + `x-context-node`);
  the frontend gets `to_client()` (the flow) and sends `sincpro-context` back. On the same store the
  receiver reads the flow live; with a store of its own, the snapshot.
- **Cache, idempotency, drafts, runs, leases never travel:** they live in the store, keyed by what
  the context says (tenant, user, `by=`).
- **Identity is free:** every execution has `execution_id` / `causation_id` / `correlation_id` on
  every signal; events recorded, published or saved inside an execution join its chain.

## References

- [references/levels-and-writes.md](references/levels-and-writes.md) — the tree, navigation, the two writes, scopes, values by type, the standard keys
- [references/threads.md](references/threads.md) — pools, threads, async, why the framework hands it on
- [references/providers-and-requirements.md](references/providers-and-requirements.md) — `context_provider`, `context_schema`, `requires_context`, `Secret`
- [references/drafts.md](references/drafts.md) — what a form stores between requests, by user or session, where the context is stored; conflicts; activating with `refuse_stale`
- [references/stores-and-propagation.md](references/stores-and-propagation.md) — `ContextStore`, codecs, the context shared across services (`billing.store_context_in`, `ContextLevel.GLOBAL`), `root.share`, `inject`/`extract`, the frontend

Framework specification and executable examples: `docs/core/context.md`.

## Related

- Interceptors, error handlers, `replaces=`: `sincpro-framework-core`
- Entrypoints that open the flow (REST, RPC, gRPC, MCP, queue, context map): `sincpro-framework-entrypoints`
- Settings shapes and `Secret`: `sincpro-framework-settings`
- Events joining the chain, brokers: `sincpro-framework-domain-events`
- Logs, spans, metrics reading the context: `sincpro-framework-observability`
- `KeyValueStore` adapters (Redis, Valkey, Memcached): `sincpro-framework-caching`
