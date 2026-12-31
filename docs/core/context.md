# Execution context

The context is the memory of what is running. It knows who is calling, for which company, in which language
and as part of what, and any code reads it with `use_context()`, with nothing passed to it. It is also the
store of the runtime: the cache, the drafts, the sessions, the leases and eight things more are saved where
the context says, and one line puts them all in the Redis that every replica shares.

## The problem: whose invoice is it, and where is its draft?

Two people look for the same invoice at the same moment, one from each company. The handler and the
repository are the same objects for both of them, so an attribute `current_tenant` on either would show
one the invoice of the other. Passing the company as an argument works, and then the user, the language
and the trace are needed too, and fourteen functions receive four values only to hand them on. A thread
that somebody starts in the middle has none of it, and neither has the service at the other end of a call.

There is more to remember than who is calling. A form that is half filled, a session, the rate of the day,
the answer of a payment that may arrive twice: each one outlives the call, and belongs to somebody. With a
connection, a key and an idea of the owner in each component, a service has twelve of them to configure.
The day it runs on two machines, the draft that was typed on one is not on the other.

## The engineering concept

- A [context variable](https://peps.python.org/pep-0567/) gives the same expression a value for each flow
  that runs: each request, each task. Python has them since 3.7.
- Between processes something has to carry it.
  [Context propagation](https://opentelemetry.io/docs/concepts/context-propagation/) puts it in the headers
  of a request or of a message, in the formats of [Trace Context](https://www.w3.org/TR/trace-context/) and
  [Baggage](https://www.w3.org/TR/baggage/).
- What outlives a call is not of the process that ran it. [A process has no state](https://12factor.net/processes)
  of its own, and what has to last goes to a store that every replica reaches.
- It is not a **bounded context**, which says who owns the meaning of *invoice*. One bounded context
  serves thousands of execution contexts.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| Objects of the request: [`g` of Flask](https://flask.palletsprojects.com/en/stable/appcontext/), `RequestContextHolder` of Spring | A global that answers for the current request | Short to write. Exists only while there is a request of HTTP |
| [An argument in every function](https://go.dev/blog/context) (`ctx` of Go) | It is always in sight | Nothing hidden, and it is in every signature |
| `env.context` of Odoo | A dictionary on each set of records, copied when something changes | Travels with the data. Any key means something somewhere |
| Baggage of OpenTelemetry | Pairs of text in a header | A standard between services. It has no levels and no types |
| A setting for each thing that is saved: [`CACHES`](https://docs.djangoproject.com/en/stable/topics/cache/) and [`SESSION_ENGINE`](https://docs.djangoproject.com/en/stable/topics/http/sessions/) of Django | Each library has its connection, its keys and its lifetime | Each one is chosen apart, and each one decides again whose a key is |

## How Sincpro does it, and why

It has two halves, and one object reaches both.

```mermaid
flowchart TB
    Code["A use case, a hook,<br/>a repository, an adapter"] -- "who is calling?" --> Known
    Components["The cache, the drafts,<br/>the sessions, the leases…"] -- "where, and whose?" --> Saved
    subgraph Context["use_context()"]
        Known["What is known:<br/>a tree of values"]
        Saved["What is saved:<br/>twelve sections"]
    end
    Known -. "the company and the user" .-> Saved
    Saved -- "store_context_in(…)" --> Shared[("The store that<br/>every replica shares")]
```

**What is known** is about whoever is calling, and lasts as long as the call. A value of the process is known to
every call, and one of a bounded context, to every call of it.

- **It is a tree, and nothing is overwritten.** The process, the bounded context, the entrance, each
  execution and each block has its node. A value is looked for from the nearest one up, so a use case can
  work for another company in a block and its caller never knows. `origin(key)` says who said it.
- **It is read as a dictionary, from anywhere.** `self.context` in a use case, and `use_context()` in a
  hook or an adapter, with nothing passed to them.
- **What is missing is derived or refused.** A provider answers a token from the number of a customer, once
  for each scope. `@requires_context` refuses a use case before it begins if nobody said it.
- **It travels.** The simple values go in the headers of each call to another service and of each message,
  and the other side opens its flow with them. What belongs to a process stays in it.

**What is saved** outlives the call, and is there for whoever comes next.

- **No component has a store of its own**, unless it is handed one. It asks the context where its section
  goes: the bounded context says, then the process, and when nobody says it is the memory of this process. So
  one line moves them all, a test begins with nothing, and any section can have a store apart.
- **It has an owner, and the first half says who.** A draft or a cached answer belongs to the company and the
  user of the call. Nobody reaches another's by writing its key.
- **No call waits for its store.** It is this process's memory first. If the store does not answer, the
  context goes on with what it has, and only what promises to be saved fails.

<a id="scope"></a>

```mermaid
flowchart TB
    Root["ROOT: the process"] --> Billing["BUS: billing"]
    Root --> Sales["BUS: sales"]
    Sales --> Entry["ENTRYPOINT: a request<br/>tenant acme, user ana"]
    Entry --> Service["APPLICATION: CommandConfirmSale"]
    Service --> Feature["FEATURE: CommandCheckCredit"]
    Service --> Scope["SCOPE: a block<br/>tenant beta"]
    Scope --> Audit["FEATURE: CommandAudit<br/>reads beta"]
    Feature -. "tenant_id? looks up" .-> Entry
```

## Executable example

### Open a scope and call a Feature

```python
from sincpro_framework import ApplicationService, DataTransferObject, Feature, BoundedContext
from sincpro_framework.context import Context, ContextLevel, EntrypointKind, use_context


class CommandConfirmSale(DataTransferObject):
    sale_id: str


class CommandCheckCredit(DataTransferObject):
    pass


sales = BoundedContext("sales-context", log_after_execution=False)
seen: list[Context] = []


@sales.feature(CommandCheckCredit)
class CheckCredit(Feature):
    def execute(self, dto: CommandCheckCredit) -> None:
        seen.append(self.context)


@sales.app_service(CommandConfirmSale)
class ConfirmSale(ApplicationService):
    def execute(self, dto: CommandConfirmSale) -> None:
        seen.append(use_context())                     # the same, from anywhere
        self.feature_bus(CommandCheckCredit())


with sales.context({"tenant_id": "acme", "user_id": "ana", "lang": "es"}):
    sales(CommandConfirmSale(sale_id="S-1"))

confirm, check = seen
assert check["tenant_id"] == "acme" and check.get("timezone", "UTC") == "UTC"
assert isinstance(check, dict)                         # json.dumps(check), **check
```

Each node says what it is and what is above it.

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
said_by = check.origin("tenant_id")
assert said_by is not None and said_by.level is ContextLevel.ENTRYPOINT
```

### Write for the call, or for this step only

```python
class CommandStamp(DataTransferObject):
    pass


orders = BoundedContext("orders-context", log_after_execution=False)


@orders.feature(CommandStamp)
class Stamp(Feature):
    def execute(self, dto: CommandStamp) -> None:
        self.context["note"] = "the whole call sees this"
        use_context().set("pos_id", 3)                 # this use case and what it runs, only


with orders.context({"tenant_id": "acme"}):
    orders(CommandStamp())
    assert orders.current_context()["note"] == "the whole call sees this"
    assert "pos_id" not in orders.current_context()

    with use_context().scoped({"tenant_id": "beta"}) as block:      # another company, for a block
        assert block["tenant_id"] == "beta"
    assert use_context()["tenant_id"] == "acme"
```

### An object for the whole process

A value can be stored under its type.

```python
from dataclasses import dataclass


@dataclass
class BankAddress:
    url: str


use_context().root.set(BankAddress, BankAddress(url="https://bank.example"))
with sales.context({"tenant_id": "acme"}):
    assert use_context()[BankAddress].url == "https://bank.example"
```

### Derived when it is missing, refused when nobody can

```python
from enum import IntEnum
from typing import TypedDict

from pydantic import Secret

from sincpro_framework import exceptions
from sincpro_framework.context import requires_context


class Environment(IntEnum):
    PRODUCTION = 1
    TEST = 2


class TaxContext(TypedDict, total=False):
    token: Secret[str]
    environment: Environment
    company_number: str


tax = BoundedContext("tax-context", log_after_execution=False)
tax.context_schema(TaxContext)                         # what a scope is opened with, typed


@tax.context_provider(needs=["company_number"], gives=["token", "environment"])
def credentials(context):                              # once per scope, when one is missing
    return {"token": Secret(f"token-of-{context['company_number']}"), "environment": 2}


class CommandSendInvoice(DataTransferObject):
    pass


@tax.feature(CommandSendInvoice)
@requires_context("token", "environment")
class SendInvoice(Feature):
    def execute(self, dto: CommandSendInvoice) -> None:
        seen.append(self.context)


with tax.context({"company_number": "N-1"}):
    tax(CommandSendInvoice())
assert seen[-1]["token"].get_secret_value() == "token-of-N-1"

try:
    tax(CommandSendInvoice())                          # no company: nothing gives the token
except exceptions.ContextRequired as refused:
    assert refused.missing == ["token", "environment"]
```

### Where everything is saved

```python
from datetime import timedelta

from sincpro_framework.context import StoreSection, store_context_in
from sincpro_framework.context.adapters.stores import InMemoryContexts, KeyValueContexts
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.data_layer.store.adapters.notice_channels import InMemoryNoticeChannel

shared = InMemoryKeyValue()                               # RedisKeyValue(redis)
cache = InMemoryKeyValue()                                # MemcachedKeyValue(memcached)
interactions = InMemoryContexts(entry_ttl=timedelta(days=90))      # a lifetime of its own
contexts = store_context_in(                              # the whole service, once
    shared,
    notice_channel=InMemoryNoticeChannel(),               # RedisNoticeChannel(redis)
    cache=cache,
    interactions=interactions,
)
warehouse = BoundedContext("warehouse-context")             # a bounded context that says nothing
assert warehouse.store(StoreSection.CACHE).key_value_store() is cache
assert warehouse.store(StoreSection.INTERACTIONS) is interactions
assert warehouse.store(StoreSection.DRAFTS) is contexts   # every other one, on the one store

invoicing = BoundedContext("invoicing-context")             # one with a Redis of its own
invoicing.store_context_in(KeyValueContexts(InMemoryKeyValue()))
assert invoicing.store(StoreSection.CACHE) is not warehouse.store(StoreSection.CACHE)
```

What is saved belongs to whoever is calling:

```python
with warehouse.context({"tenant_id": "acme", "user_id": "ana"}):
    use_context().drafts().save("count:7", {"boxes": 12}, origin_version=0, expected=0)
    typed = use_context().drafts().read("count:7")
    assert typed is not None and typed.values == {"boxes": 12}
with warehouse.context({"tenant_id": "acme", "user_id": "luis"}):
    assert use_context().drafts().read("count:7") is None      # it is Ana's
```

A value of the process can be the same on every replica:

```python
use_context().root.share(KeyValueContexts(InMemoryKeyValue()), "process:billing", every=timedelta(seconds=5))
use_context().root.set("maintenance", False)              # every replica reads it within 5 s
```

A test begins with nothing of this:

```python
from sincpro_framework.context import ContextStore
from sincpro_framework.test_environment.unit import fresh_context

with fresh_context() as of_the_test:
    assert use_context().root.get(ContextStore) is of_the_test
assert use_context().root.get(ContextStore) is not of_the_test
```

### Carried by a message or a request

The framework does it in each call to another service and in each event. This is what it does.

```python
from sincpro_framework.context import context_propagation


class CommandPublish(DataTransferObject):
    pass


messages = BoundedContext("messages-context", log_after_execution=False)
sent: list[dict[str, str]] = []


@messages.feature(CommandPublish)
class Publish(Feature):
    def execute(self, dto: CommandPublish) -> None:
        sent.append(context_propagation.inject(use_context()))      # headers


with messages.context({"plan": "pro"}, global_scope=True):          # the bounded context's own
    with messages.context({"tenant_id": "acme", "tenant_ids": ["acme", "beta"]}):
        messages(CommandPublish())

carried = context_propagation.extract(sent[-1])                     # the other side opens with it
assert carried["tenant_ids"] == ["acme", "beta"] and "causation_id" in carried
assert "plan" not in carried                                        # the receiver has its own
```

## Reference

### The levels

| `ContextLevel` | Whose | Lasts |
|---|---|---|
| `GLOBAL` | Every service whose process uses the same store. Only when there is one | As long as it is said |
| `ROOT` | The process | As long as it |
| `BUS` | A bounded context: `orders.context({…}, global_scope=True)` | As long as it is said |
| `ENTRYPOINT` | A request, a message, a tick: what the caller brought | The flow |
| `APPLICATION`, `FEATURE` | Each execution of a use case | It |
| `HOOK` | A hook of the repository | It |
| `SCOPE` | A block, `with use_context().scoped({…})` | The block |

### Reading

| Name | What it answers |
|---|---|
| `context["key"]`, `.get("key", default)` | The value of the nearest node that has one |
| `context[Type]` | A value stored under its type |
| `.entrypoint`, `.application`, `.feature`, `.hook`, `.bus`, `.root`, `.parent`, `.at(level)` | Another node |
| `.origin(key)`, `.own`, `.lineage()` | Who said it; what this node says itself; the way up |
| `.execution` | The [identity](execution.md) of this execution |
| `.cancelled` | Whether whoever asked is still [waiting](async.md) |
| `orders.current_context()` | The same from outside of a use case, to read: `Database(url, actor=…)` |

### Writing

| Written | Who sees it |
|---|---|
| `with orders.context({…})` | Everything called in the block |
| `self.context["key"] = value` | The whole call, from then on |
| `use_context().set("key", value)` | This use case and what it runs |
| `with use_context().scoped({…})` | What runs in the block |
| `use_context().root.set(key, value)` | The process |

### The keys the framework knows (`ContextKey`)

| Key | |
|---|---|
| `USER_ID`, `TENANT_ID`, `TENANT_IDS` | Whom the call acts for, and in which companies. With [access control](../application_components/identity/README.md), it writes them |
| `LANG`, `PREFERRED_LANGS` | The [language](language.md) of the call, and what the caller prefers |
| `TIMEZONE`, `WEEK_STARTS_ON` | What day *today* is, and where a week begins |
| `EXECUTION_ID`, `CAUSATION_ID`, `CORRELATION_ID` | Which execution, what caused it, and the flow they belong to |
| `SKIP_CHECKS` | Why this call writes without the [rules](persistence/rules.md) of its entities: an import, a migration |

### Who reads what is known

| Who | What for |
|---|---|
| [Access control](../application_components/identity/README.md) and [tenancy](../application_components/identity/tenancy.md) | Who may run it, and which records are seen |
| A [repository](persistence/README.md) | Who did it, in each event; the company of a series of numbers and of a [`ByTenant`](by-tenant.md) value; the time zone of *today* and of each month |
| A [text](language.md), and what a [failure](failures.md) says to do | The language |
| An [event](../application_components/events.md), a call to [another service](../entrypoints/remote-contexts.md) | What caused it, and the values that travel |
| [Logs, spans and reports](../application_components/observability.md) | The company, the user and the ids of the execution, with nothing written in the use case |
| A [metric](../application_components/metrics.md) | The company. What else it is split by, `BoundedContext(metric_labels=[…])` says |
| Whatever is saved | [Whose it is](#store-sections) |

### What fills it in

| Name | |
|---|---|
| `@orders.context_provider(needs=[…], gives=[…])` | Runs when a scope has what it needs and lacks what it gives |
| `@requires_context("key", …)` on a use case | Refused with `ContextRequired` when it is not there |
| `orders.context_schema(Type)` | The keys of a `TypedDict` or of a DTO are validated and typed when a scope is opened |

<a id="store-sections"></a>

### What is saved, and whose it is

| Section | What it holds | Whose, unless it is told otherwise |
|---|---|---|
| `cache` | What [`orders.cache`](../application_components/reliability/cache.md) computed, and the answers of a `Query` | The user's in the company. The answer of a `Query`, the company's |
| `idempotency` | The answer of each [write that runs once](../application_components/reliability/idempotency.md) | The user's in the company |
| `drafts` | What somebody typed and [did not save](../application_components/drafts.md) | The user's in the company |
| `sessions` | Each [sign-in](../application_components/identity/sessions.md) that lasts while it is used | Of who has its id |
| `interactions` | The state of a [process that several calls build](../application_components/interactions.md) | The user's in the company |
| `pipelines` | How far each [run](../application_components/pipelines.md) got | The company's |
| `notices` | Where each thing that a [screen listens to](../entrypoints/changes.md) stands | Of everybody who may listen |
| `leases` | Who holds a [name](../application_components/reliability/leases.md): the tick of a cron, an import | Of everybody |
| `circuits` | Whether a [system that fails](../application_components/reliability/circuit-breaker.md) is being called | Of everybody |
| `rate_limits` | How many [calls](../application_components/reliability/rate-limits.md) passed | Of everybody. With `by=`, of each user or each company |
| `auth` | What [access control](../application_components/identity/README.md) stores: revocations, refresh tokens, attempts to sign in, roles | Of each account. A role made at runtime, of a company or of all |
| `objects` | The [publications of files](../application_components/object-storage.md), and who may upload one | Of who has its id |

A cached answer is not a key of the context, and neither is a draft: each one is read with its own component.
What they share is where they are and whose they are.

<a id="store-selection"></a>

### Where it is saved

| Written | Puts there |
|---|---|
| nothing | This process's memory |
| `store_context_in(store)` (`sincpro_framework.context`) | The process, and what every bounded context saves |
| `orders.store_context_in(store)` | All of this one's, and nothing of the others |
| either of them, with `cache=`, `idempotency=`, `drafts=`, `sessions=`, `interactions=`, `pipelines=`, `notices=`, `leases=`, `circuits=`, `rate_limits=`, `auth=`, `objects=` | That section on a store of its own |
| `use_context().drafts(store=…)`, and the same in `leases`, `notices`, `sessions` | This time only |

A store is a `KeyValueStore` (`RedisKeyValue`, `MemcachedKeyValue`, `DynamoKeyValue`, a table, memory) or a
`KeyValueContexts` over one, with a lifetime and a codec of its own. Each replica has to name the same
one: two processes with the same configuration in memory have two stores. Moving a section moves no data.

<a id="propagation"></a>

### What crosses to another process

| Travels | Stays |
|---|---|
| Text, numbers, booleans, lists of them, one level of a dictionary, and the value of a `Secret` | An object, a connection, a function |
| What was said from the entrance down | What the process and the bounded context say: the other side has its own |
| The ids of the execution, and the trace, in their own headers | |

The headers are `x-correlation-id`, `x-causation-id`, `x-execution-id`, `traceparent`, `baggage` and
`sincpro-context`. When both sides share a store, the receiver reads the chain itself, and also what is
written on it after it was sent. When they do not, it has a copy of what travelled. With only the ids, it
has the thread to follow and none of the values.

It is the same over HTTP, over a broker and in the process of a `BackgroundQueue`. A cron inherits nothing:
the clock calls it, and its context says which cron it is and for when.

<a id="outage"></a>

### When the store does not answer

| | |
|---|---|
| The context, the shared levels | Go on with what this process has, and what it writes is sent later |
| [Cache](../application_components/reliability/cache.md), [circuits](../application_components/reliability/circuit-breaker.md), [rate limits](../application_components/reliability/rate-limits.md) | Go on without it |
| Drafts, sessions, leases, idempotency, runs of a pipeline | Fail: they promised to save it |

After a failure it is not asked again for five seconds, and it is said once in the log. Give the client of
the store a short timeout and no retries of its own: `RedisKeyValue.from_url(url)` does.

### Where a value belongs

| Value | Goes in | Because |
|---|---|---|
| The number of the invoice that is asked for | The DTO | It is the question |
| The company, the user, the language | The context | Every step below needs the same |
| The repository, the client of the bank | A [dependency](composition.md) | It lives as long as the service |
| A form halfway | A [draft](../application_components/drafts.md) | It outlives the call, and has an owner |
| The invoice | The [repository](persistence/README.md) | It is the business's |

## Diagnose a scope or a store

| Observation | Inspect |
|---|---|
| A use case has no tenant | `use_context().lineage()`: which node should have said it. In a thread, whether it was [handed on](async.md) |
| It has one that nobody expected | `use_context().origin("tenant_id")` |
| A draft is not there on another replica | `orders.store(StoreSection.DRAFTS)` on both, and the keys of its owner |
| Two services disagree | Whether they share a store, or one has a copy of what was sent |

## What it does not do

- **It is no permission.** `tenant_id` in the context is what somebody said, until
  [access control](../application_components/identity/README.md) or
  [tenancy](../application_components/identity/tenancy.md) decides it.
- **It hides nothing.** What is put in it goes in the logs, the spans and the headers.
  `BoundedContext(hide_in_logs=[…])` takes a key out of the first two. Out of the headers, only not putting
  it there.
- **It is not where a use case hides an argument.** A total, a list of lines or a flag of the business is a
  field of the DTO: whoever calls has to see that it is needed.
- **It saves no business.** What is in a store expires.

[Facade](../../sincpro_framework/context/entrypoint/facade.py) ·
[Executions](../../tests/context/test_executions.py) ·
[Propagation](../../tests/context/test_propagation_rules.py) ·
[Shared context](../../tests/context/test_shared_context.py) ·
[Stores](../../tests/context/test_store_sections.py) ·
[Outage](../../tests/context/test_store_outage.py) · [Execution](execution.md)
