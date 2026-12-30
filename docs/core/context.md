# Execution context

The execution context is a scoped view of information used by a call. It can contain identity,
tenant selection, language, correlation identifiers and project-specific attributes. A Feature
gets this view through `self.context`. Code that participates in the flow can read it through
`use_context()`. Repositories, provider clients and other composed dependencies use dependency
registration. Their connection objects do not belong in propagated request data.

For the conceptual model and its relationship to Python and distributed tracing, read
[Why execution context exists](context-model.md).

<a id="scope"></a>

## Scope and lifetime

A bounded context is the owner of application behavior. The bus represents that owner in the
runtime. An execution context is a node and its inherited values. Opening a node augments the
effective view for the current flow and leaves its parents in place. Exiting the scope restores
the prior view, including when an operation fails.

| Scope | Typical data | Lifecycle |
|---|---|---|
| Global and process | Process configuration and shared values | Larger than any bus invocation. Sharing uses the process store. |
| Bounded-context bus | Values owned by a named context | Local by default. Select the bus store to share them. |
| Entrypoint and nested scopes | Data accepted or derived at an application boundary | Visible to the flow opened at that boundary. |
| Execution | Identity and state of a specific handler invocation | Unique execution ID, linked to its cause and correlation. |

Providers can derive missing keys. Requirements can refuse an operation if required context
is still absent. A context schema validates the fields the host declares. Treat wire values
as input at the boundary. A carried user or tenant value requires the deployment's identity
and membership policy before it can stand for an access decision.

<a id="store-selection"></a>

## Select the store at the owner boundary

Context storage and domain persistence are separate concerns. An invoice repository writes
business records. A context store can back the execution tree and facilities such as drafts,
leases and idempotency. Moving a facility to a different store does not change which database
transaction owns a business write.

| Configuration | What it controls |
|---|---|
| Process `store_context_in(...)` | Process/global state and the inherited backing store for contexts without an override |
| `billing.store_context_in(...)` | Billing's bus level and the executions that hand their context on, plus the default backing for its eligible facilities |
| `billing.store_context_in(..., drafts=..., cache=...)` | Places named sections on their own providers while other Billing sections use Billing's default |
| `self.context.drafts(store=...)` | Supplies the backing explicitly for that facility |

With a bus override, its own sections and default win over the process sections. The global
and process levels keep using the process store. A named section can isolate one workload
without creating a bounded context per Feature. If a Feature needs a truly private adapter,
register it as a dependency or pass it through the capability's supported override.

For replicas, wire the same store destinations, bus identity and facility-specific keys.
In-memory stores are suitable for tests and local operation. The same in-memory configuration
in two processes creates two independent stores.

<a id="propagation"></a>

## Cross a process boundary

A receiver with the same shared store can read a referenced execution chain. If it uses a
different store, the carried values can give it a snapshot. If the caller supplies only IDs,
those IDs alone cannot recreate missing values. Transport rules control which values travel.
Keep secrets, adapters and process objects in their local configuration. Correlation tracks
the flow and causation tracks the parent call or message.

The chain is written in the store when the context is handed on: a call to a context another
service hosts, a message, a request built with `context_propagation.inject`. From then on, each
later write of those nodes reaches the store as well, so the receiver reads a value written after
the hand-off. An execution that hands nothing on makes no request to the store.

A store's namespace and retention are part of the deployment topology. A retained execution
node has a different lifetime from a draft or a session. Expiring the node does not expire
the business record, and moving the process store does not migrate values from the prior
provider. Plan how callers recover at the point each kind of state expires.

For threaded callers, use the [supported handoff](async.md). For an independently hosted
bounded context, combine these propagation rules with the
[remote invocation contract](../entrypoints/remote-contexts.md).

<a id="outage"></a>

## Failures and replica behavior

Shared context reads can continue from process-local state when the backend is unavailable.
That state can be stale. Context updates can wait for synchronization. A facility with a
persistence or coordination contract can fail instead. Drafts, leases, idempotency and pipeline
runs need the backing their operation promises depend on. Evaluate that failure separately
from the availability of the core bus and from the availability of the domain database.

| Contract | Evidence |
|---|---|
| Nested calls preserve correlation and identify their parent | [Execution tests](../../tests/context/test_executions.py) |
| Shared, snapshot and ID-only handoffs differ | [Propagation tests](../../tests/context/test_propagation_rules.py) |
| An execution is written in the store once its context is handed on | [Shared context tests](../../tests/context/test_shared_context.py) |
| Sections and bounded contexts select their intended backend | [Store selection tests](../../tests/context/test_store_sections.py) |
| Outage behavior differs by operation | [Outage tests](../../tests/context/test_store_outage.py) |

## Diagnose a scope or store mismatch

- **The Feature lacks a caller or tenant.** Inspect the ingress identity and the current
  scope before checking the store. Confirm that the provider runs and that the required
  context is established in the flow that actually invokes the operation.
- **The same draft is missing on another replica.** Compare the bounded context, subject,
  owner keys and the configured draft section. Verify the provider destination instead of
  inferring shared storage from matching configuration names.
- **Two services disagree about a value.** Check whether the receiver had a shared-store
  node or only the carried snapshot, and which provider supplies values absent from the
  incoming flow. Check transport-specific propagation before changing the Feature.
- **The provider is unavailable.** Identify whether the operation only reads scoped data
  or writes a coordination facility. Use [the outage contract and tests](#outage) to set the
  appropriate availability expectation.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### Open a scope and call a Feature

Use this example to locate caller-supplied values, context-owned values and the Feature that reads them. Values scoped to one call should enter through its flow.

```python
from sincpro_framework import ApplicationService, DataTransferObject, Feature, UseFramework
from sincpro_framework.context import EntrypointKind, ContextLevel, use_context


class CommandConfirmSale(DataTransferObject):
    sale_id: str


class CommandCheckCredit(DataTransferObject):
    pass


sales = UseFramework("sales-context", log_after_execution=False)
seen: list = []


@sales.feature(CommandCheckCredit)
class CheckCredit(Feature):
    def execute(self, dto: CommandCheckCredit) -> None:
        seen.append(self.context)                      # the bus's context, a dict


@sales.app_service(CommandConfirmSale)
class ConfirmSale(ApplicationService):
    def execute(self, dto: CommandConfirmSale) -> None:
        seen.append(use_context())                     # the same, from anywhere
        self.feature_bus.execute(CommandCheckCredit())


with sales.context({"tenant_id": "acme", "user_id": "ana", "lang": "es"}):
    sales(CommandConfirmSale(sale_id="S-1"))

confirm, check = seen
assert check["tenant_id"] == "acme" and check.get("tz", "America/La_Paz") == "America/La_Paz"
assert isinstance(check, dict)                         # json.dumps, **context, as always
```

### Inspect an inherited scope

Open a nested scope to override the effective view for the duration of a block. Exiting restores the previous scope.

```python
assert [one.level for one in check.lineage()] == [
    ContextLevel.FEATURE,
    ContextLevel.APPLICATION,
    ContextLevel.ENTRYPOINT,
    ContextLevel.BUS,
    ContextLevel.ROOT,
]
assert check.entrypoint is not None and check.entrypoint.kind is EntrypointKind.DIRECT
assert check.application is not None and check.application.label == "CommandConfirmSale"
assert check.origin("tenant_id").level is ContextLevel.ENTRYPOINT
```

### Write into the intended scope

Choose the API by the scope you need to modify. Before writing identity, tenant or language, decide which operation or caller owns that value and how long it should be visible.

```python
class CommandStamp(DataTransferObject):
    pass


orders = UseFramework("orders-context", log_after_execution=False)


@orders.feature(CommandStamp)
class Stamp(Feature):
    def execute(self, dto: CommandStamp) -> None:
        self.context["note"] = "the whole call sees this"     # the scope of the call
        use_context().set("pos_id", 3)                        # this node: what it runs, only


with orders.context({"tenant_id": "acme"}):
    orders(CommandStamp())
    assert orders.current_context()["note"] == "the whole call sees this"
    assert "pos_id" not in orders.current_context()

    with use_context().scoped({"tenant_id": "beta"}) as block:   # a child scope for a block
        assert block["tenant_id"] == "beta"
    assert use_context()["tenant_id"] == "acme"
```

```python
class CommandAudit(DataTransferObject):
    pass


audits = UseFramework("audits-context", log_after_execution=False)
audited: list = []


@audits.feature(CommandAudit)
class Audit(Feature):
    def execute(self, dto: CommandAudit) -> None:
        audited.append(use_context())


@audits.app_service(CommandConfirmSale)
class ConfirmAndAudit(ApplicationService):
    def execute(self, dto: CommandConfirmSale) -> None:
        use_context().set("tenant_id", "beta")              # this service works for beta
        with use_context().parent.scoped():                 # the audit runs with what came in
            self.feature_bus.execute(CommandAudit())


with audits.context({"tenant_id": "acme"}):
    audits(CommandConfirmSale(sale_id="S-2"))

assert audited[0]["tenant_id"] == "acme"
```

```python
from dataclasses import dataclass


@dataclass
class SiatSettings:
    url: str


use_context().root.set(SiatSettings, SiatSettings(url="https://siat.example"))
with sales.context({"tenant_id": "acme"}):
    assert use_context()[SiatSettings].url == "https://siat.example"
```

### Hand context to a worker thread

Choose an explicit framework handoff when a worker needs the submitted flow. Keep thread and provider lifetimes separate from the request object.

```python
from sincpro_framework.context import ContextExecutor, ContextThread, in_context

with sales.context({"tenant_id": "acme"}):
    with ContextExecutor(max_workers=4) as pool:                # every task, the submitter's context
        tenants = list(pool.map(lambda _: use_context()["tenant_id"], range(4)))
    thread = ContextThread(target=lambda: tenants.append(use_context()["tenant_id"]))
    thread.start()
    thread.join()

assert tenants == ["acme"] * 5
```

### Configure derived and required values

A schema checks the declared input shape. A provider can derive a missing value, and a requirement can refuse to execute without it. Test explicit input and missing input separately.

```python
from enum import IntEnum
from typing import TypedDict

from pydantic import Secret

from sincpro_framework.context import requires_context
from sincpro_framework import exceptions


class Environment(IntEnum):
    PRODUCTION = 1
    TEST = 2


class SiatContext(TypedDict, total=False):
    TOKEN: Secret[str]
    SIAT_ENV: Environment
    nit_id: str


siat = UseFramework("siat-context", log_after_execution=False)
siat.context_schema(SiatContext)                       # what a scope opens with, typed


@siat.context_provider(needs=["nit_id"], gives=["TOKEN", "SIAT_ENV"])
def credentials(context):                              # "I want context": derived once per scope
    return {"TOKEN": Secret(f"token-of-{context['nit_id']}"), "SIAT_ENV": 2}


class CommandSendInvoice(DataTransferObject):
    pass


@siat.feature(CommandSendInvoice)
@requires_context("TOKEN", "SIAT_ENV")                 # declared: refused when missing
class SendInvoice(Feature):
    def execute(self, dto: CommandSendInvoice) -> None:
        seen.append(self.context)


with siat.context({"nit_id": "N-1"}):
    siat(CommandSendInvoice())

sent = seen[-1]
assert sent["TOKEN"].get_secret_value() == "token-of-N-1"
assert sent.to_client()["TOKEN"] == "token-of-" + sent["nit_id"]   # it travels, as its value

try:
    siat(CommandSendInvoice())                          # no nit_id: nothing provides the token
except exceptions.ContextRequired as refused:
    assert refused.missing == ["TOKEN", "SIAT_ENV"]
```

### Give a bounded context its own store

The executable sequence uses memory providers to demonstrate the composition. A replicated deployment substitutes shared providers with the same destination and identity on every replica.

```python
from sincpro_framework.settings import SincproConfig


class SharedSettings(SincproConfig):
    redis_url: str = "redis://localhost:6379/0"


class BillingSettings(SharedSettings): ...


class ServiceSettings(SharedSettings):
    billing: BillingSettings
```

```python
from sincpro_framework import UseFramework
from sincpro_framework.context import store_context_in
from sincpro_framework.context.adapters.stores import KeyValueContexts
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue

# the service's wiring: the process level, the global, every context without a store of its own
store_context_in(InMemoryKeyValue())   # RedisKeyValue(redis.Redis.from_url(settings.redis_url))

# billing/infrastructure/dependencies.py — billing's own, beside its database
# (Repository(Database(settings.billing.database_url)))
invoicing = UseFramework("invoicing", log_after_execution=False)
invoicing.store_context_in(
    KeyValueContexts(InMemoryKeyValue())   # RedisKeyValue(redis.Redis.from_url(settings.billing.redis_url))
)
```

### Select the backing store at composition time

The process store supplies the default. Set the bus-level store when the application needs an isolated context boundary.

```python
from datetime import timedelta

from sincpro_framework.context import ContextStore, store_context_in
from sincpro_framework.context.adapters.stores import KeyValueContexts
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue

contexts = store_context_in(KeyValueContexts(InMemoryKeyValue()))   # RedisKeyValue(redis) in production
assert use_context().root.get(ContextStore) is contexts             # the process's
sales.store_context_in(contexts)                                    # or one bus: its own store
```

### Route one facility to a named store section

This is the finer-grained option. Keep an independent cache or draft backing without moving the context store. Verify the selected section inside the operation, as the [draft example](../application_components/drafts.md) does.

```python
from sincpro_framework.context import StoreSection, store_context_in
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.data_layer.store.adapters.notice_channels import InMemoryNoticeChannel

one = InMemoryKeyValue()                                  # RedisKeyValue(redis)
cache = InMemoryKeyValue()                                # MemcachedKeyValue(memcached)
interactions = InMemoryContexts(entry_ttl=timedelta(days=90))   # its own lifetime
contexts = store_context_in(
    one,
    notice_channel=InMemoryNoticeChannel(),               # RedisNoticeChannel(redis): what wakes screens
    cache=cache,
    interactions=interactions,
)
orders = UseFramework("orders")                           # a bounded context with no store of its own
assert orders.store(StoreSection.CACHE).key_value_store() is cache
assert orders.store(StoreSection.INTERACTIONS) is interactions
assert orders.store(StoreSection.DRAFTS) is contexts      # every other section: the one store
```

```python
use_context().root.share(KeyValueContexts(InMemoryKeyValue()), "process:billing", every=timedelta(seconds=5))
use_context().root.set("maintenance", False)            # every replica reads it within 5 s
```

```python
from sincpro_framework.test_environment.unit import fresh_context

with fresh_context() as kept:                                 # a new memory, its own caches
    assert use_context().root.get(ContextStore) is kept
assert use_context().root.get(ContextStore) is not kept     # the process as it was
```

### Apply a provider timeout and plan for an outage

Refer to the [outage contract](#outage) to decide whether an operation can continue with its local view or must fail when its backing facility loses coordination.

```python
# redis.Redis.from_url(url, socket_connect_timeout=0.5, socket_timeout=0.5,
#                      retry=Retry(NoBackoff(), 0))  — fail fast, the context falls back by itself
```

### Carry execution context across a transport

Check which fields and identifiers the selected protocol carries, and what remains available if the receiver cannot read the sender’s store.

```python
from sincpro_framework.context import context_propagation


class CommandPublish(DataTransferObject):
    pass


messages = UseFramework("messages-context", log_after_execution=False)


@messages.feature(CommandPublish)
class Publish(Feature):
    def execute(self, dto: CommandPublish) -> None:
        seen.append(context_propagation.inject(use_context()))   # what a message or a request carries


with messages.context({"plan": "pro"}, global_scope=True):      # the bounded context's own level
    with messages.context({"tenant_id": "acme", "tenant_ids": ["acme", "beta"]}):
        messages(CommandPublish())

carried = context_propagation.extract(seen[-1])                 # what the other side opens its flow with
assert carried["tenant_ids"] == ["acme", "beta"] and "causation_id" in carried
assert "plan" not in carried                                    # the receiver reads its own level
```
