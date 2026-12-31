# Cache

A cache answers again what was already computed: the exchange rate of the day, the schema of a tenant,
the balance of a customer until somebody writes an invoice. `billing.cache` is a line where the context
is composed, or a decorator on a function. The use case is written as if there were none.

## The problem: the same question two hundred times a minute

The home page of the portal shows the balance of the customer. It adds up four thousand invoices, and
each customer opens it ten times a day. Somebody puts the answer in Redis for five minutes. Now a customer
who has just paid sees the debt for five minutes and pays again. A second one belongs to two companies and
sees the balance of the other. And every five minutes, when the answer expires, forty requests find
nothing at once and all of them add up the four thousand invoices.

## The engineering concept

- [Cache aside](https://learn.microsoft.com/en-us/azure/architecture/patterns/cache-aside): ask the cache,
  and on a miss compute and store.
- Serving the old answer while somebody computes the new one, or while the source is down, are
  *stale-while-revalidate* and *stale-if-error* of
  [RFC 5861](https://www.rfc-editor.org/rfc/rfc5861).
- Everybody finding it expired at once is a *stampede*. Recomputing a little before, at random, prevents it
  ([XFetch](https://doi.org/10.14778/2757807.2757813), Vattani and others, 2015).

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| `functools.lru_cache` | In the memory of the process | One line. Each replica has its own, and nothing expires |
| [Django](https://docs.djangoproject.com/en/stable/topics/cache/), [Spring](https://docs.spring.io/spring-framework/reference/integration/cache.html) | A decorator with a key written by hand | The key is where the bugs are: what it forgets is shared |
| HTTP: a CDN, `Cache-Control` | Keeps whole answers by address | For what is public. Knows no user and no invoice |
| A materialized view, a [read model](../events.md) | The answer is stored when the data changes | Never stale. More to write and to rebuild |

## How Sincpro does it, and why

- **The answer of a query is dropped by what it read.** The repository notes each aggregate that was read,
  and a commit that writes one of them lets the answer go, on every replica. The time to live is the net
  below, not the mechanism.
- **An answer belongs to somebody.** The tenant is always part of the key, and the caller too when record
  or field rules decide what each one sees. What is the same for all is said: `owned_by=()`.
- **One computes, the others do not wait for nothing.** Whoever takes the key computes it. The rest get the
  old value while it is allowed, or wait a second at most.
- **It is stored where the context is.** Nothing to configure to begin: memory, and the Redis of the
  service when there is one.
- **A cache that is down answers.** The store is bypassed for half a minute, and each process holds its
  own values meanwhile. Only `invalidate` raises, because one that is missed is a wrong answer.
- **A command never asks it.** Nothing prevents it, and it is a mistake: a decision is made with what the
  database says now.

```mermaid
flowchart TD
    Ask["billing(QueryBalance)"] --> Held{"An answer for this<br/>tenant and customer?"}
    Held -- "yes, and nothing it read<br/>was written since" --> Fresh{"Within its time?"}
    Fresh -- yes --> Hit["Answered. The use case does not run"]
    Fresh -- "just past it" --> Stale["The old one, while one<br/>caller computes the new one"]
    Held -- no --> Lead{"Is somebody<br/>computing it?"}
    Lead -- no --> Compute["The use case runs.<br/>Stored, with what it read"]
    Lead -- yes --> Wait["Waits for that answer"]
    Commit["Commit that writes an Invoice"] -.->|lets go of what read one| Held
```

## Executable example

### A function, for a while

```python
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sincpro_framework import BoundedContext

payments = BoundedContext("payments", log_after_execution=False)
asked: list[str] = []


@payments.cache                                             # a minute
def exchange_rate(currency: str, day: date) -> Decimal:
    asked.append(currency)
    return Decimal("6.96")


@payments.cache.ttl(timedelta(minutes=10), vary_by="language")    # and one value per language
def product_names(category: str) -> list[str]:
    return ["Chair"]


@payments.cache.sliding(timedelta(minutes=30), timedelta(hours=8))   # while it is still asked for
def session_limits(user: str) -> dict[str, int]:
    return {"daily": 1000}


@payments.cache.ttl(timedelta(minutes=5), fail_safe=timedelta(hours=1))   # the last good one,
def bank_holidays(year: int) -> list[str]:                                # while the source fails
    return ["2026-08-06"]


assert exchange_rate("USD", date(2026, 10, 24)) == exchange_rate("USD", date(2026, 10, 24))
assert asked == ["USD"]
exchange_rate.invalidate("USD", date(2026, 10, 24))             # here, and on every replica
```

### The answer of a query

The use case is an ordinary one. Where the context is composed, one line says that its answers are
cached.

```python
from dataclasses import dataclass

from sincpro_framework import ApplicationService, DataTransferObject
from sincpro_framework.data_layer.caching import QueryCachePolicy
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Criteria, Entity


@dataclass
class Customer(Entity):
    name: str = ""


@dataclass
class Invoice(Entity):
    customer_id: str = ""
    total: int = 0


class QueryBalance(DataTransferObject):
    customer_id: str


class ResponseBalance(DataTransferObject):
    customer: str
    balance: int


repository = MemoryRepository()
repository.save(Customer(id="c1", name="Ana"))
repository.save(Invoice(id="i1", customer_id="c1", total=100))
billing = BoundedContext("billing", log_after_execution=False)
billing.add_dependency("repository", repository)
computed: list[str] = []


@billing.app_service(QueryBalance)
class Balance(ApplicationService):
    def execute(self, dto: QueryBalance) -> ResponseBalance:
        computed.append(dto.customer_id)
        customer = self.repository.get(Customer, dto.customer_id)
        of_customer = {"field": "customer_id", "operator": "=", "value": dto.customer_id}
        invoices = self.repository.fetch_all(
            Invoice, Criteria.model_validate({"selection": of_customer})
        )
        return ResponseBalance(customer=customer.name, balance=sum(one.total for one in invoices))


caching = billing.cache.queries(QueryBalance, QueryCachePolicy(ttl=timedelta(minutes=5)))

with billing.context({"tenant_id": "acme"}):
    first = billing(QueryBalance(customer_id="c1"), ResponseBalance)
    again = billing(QueryBalance(customer_id="c1"), ResponseBalance)
    assert first == again == ResponseBalance(customer="Ana", balance=100)
    assert computed == ["c1"]
    assert {one.rsplit(".", 1)[-1] for one in caching.depends_on(QueryBalance(customer_id="c1"))} == {
        "Customer", "Invoice"
    }
```

A write lets it go. Over a database, `invalidate_on_commit(database, billing.cache.queries())` does it by
itself after each commit; here, in memory, it is said by hand.

```python
with billing.context({"tenant_id": "acme"}):
    repository.save(Invoice(id="i2", customer_id="c1", total=50))
    caching.invalidate(Invoice)
    assert billing(QueryBalance(customer_id="c1"), ResponseBalance).balance == 150
assert computed == ["c1", "c1"]
```

### A value of another system, by hand

An adapter imports no bus: it is given the cache. On a store the replicas share a value is bytes, so it
goes with a codec.

```python
from sincpro_framework.data_layer.caching import CacheFacade
from sincpro_framework.data_layer.caching.adapters.json_codec import JsonCodec


class CatalogClient:
    def __init__(self, cache: CacheFacade) -> None:
        self.products = cache.ttl(timedelta(hours=1), namespace="catalog")
        self.calls = 0

    def products_of(self, tax_number: str) -> list[str]:
        return self.products.get_or_compute(
            tax_number, lambda: self._ask(tax_number), JsonCodec(list[str])
        )

    def _ask(self, tax_number: str) -> list[str]:
        self.calls += 1
        return ["P-1"]


catalog = CatalogClient(payments.cache)                     # in infrastructure/dependencies.py
payments.add_dependency("catalog", catalog)
assert catalog.products_of("1023") == catalog.products_of("1023") == ["P-1"]
assert catalog.calls == 1
```

### Served while its version is the same

```python
versions = {"acme": "v1"}
decoded: list[str] = []


@payments.cache.versioned(lambda tenant: versions[tenant], near=timedelta(seconds=30), owned_by=())
def schema_of(tenant: str) -> dict[str, str]:
    decoded.append(tenant)
    return {"version": versions[tenant]}


assert schema_of("acme") == schema_of("acme") == {"version": "v1"}
versions["acme"] = "v2"
assert schema_of("acme") == {"version": "v2"}
assert decoded == ["acme", "acme"]
```

### What a job computes and the requests only read

A summary that takes a minute or costs money is computed by one job, for every replica. A request
answers with what there is and never waits.

```python
class Summary(DataTransferObject):
    text: str


SUMMARY = JsonCodec(Summary)
summaries = payments.cache.ttl(timedelta(days=30), owned_by=(), namespace="summaries")


def text_of(key: str) -> str:                                # a request
    found = summaries.get(key, SUMMARY)
    return "still being written" if found is None else found.text


assert text_of("k-1") == "still being written"
summaries.set("k-1", Summary(text="Three invoices, one overdue"), SUMMARY)      # the job
assert text_of("k-1") == "Three invoices, one overdue"
```

### The source is down

```python
from sincpro_framework.data_layer.caching import FailSafe
from sincpro_framework.test_environment.unit import ManualClock

clock = ManualClock(datetime(2026, 9, 29, 12, 0, tzinfo=UTC))
desk = BoundedContext("front-desk", log_after_execution=False)
desk.cache.now = clock.now                                   # a test moves the clock
is_down = [False]


@desk.cache.ttl(
    timedelta(minutes=5),
    fail_safe=FailSafe(serve_for=timedelta(hours=1), errors=[ConnectionError, TimeoutError]),
)
def rate_of(currency: str) -> str:
    if is_down[0]:
        raise ConnectionError("the bank is not answering")
    return "6.96"


before = rate_of("USD")
is_down[0] = True
clock.advance(minutes=6)                                     # its time passed, and nobody answers
assert rate_of("USD") == before
```

## Reference

### `billing.cache`, and `cache` for the whole service (`from sincpro_framework import cache`)

| Configured with | A value is served |
|---|---|
| `@billing.cache` | A minute, and ten seconds more while one caller computes the next |
| `.ttl(ttl, stale_for=, jitter=0.1)` | For that time, spread a little so that values stored together do not expire together |
| `.sliding(idle_for, at_most)` | While it is asked for, and never past `at_most` |
| `.versioned(current, version_of=, trusted_for=, ttl=)` | While `current(…)` answers the version it was computed at. It is asked with the arguments of the function |
| `billing.cache(CachePolicy(freshness=, validation=, failure=))` | As those three say: `Freshness`, `Validation` and `FailurePolicy` of the project's |

| Option of each one | Effect |
|---|---|
| `fail_safe=timedelta(…)`, or a `FailSafe` with the errors it covers | The last good value while the source fails |
| `vary_by=` | A value for each of these keys of the context, beside the tenant and the user |
| `owned_by=()` | One value for everybody |
| `near=` | A copy in this process for that long, already decoded. Another replica's `invalidate` is seen that late |
| `namespace=` | Tells two caches that use the same keys apart |

| By hand | |
|---|---|
| `.get_or_compute(key, compute, codec)` | The value, or the computed one, stored |
| `.get(key, codec, default)` | The value, and nothing is computed. `default` tells a stored `None` from nothing |
| `.set(key, value, codec)` | Stored, unless it is larger than `max_bytes`: it answers which |
| `.invalidate(key, codec)`; `function.invalidate(…)` on a decorated one | Dropped, here and on every replica |

A function decorated with no return type, or a value with no codec, stays in this process even over a
shared store, and the log says so once.

### `billing.cache.queries(Query, QueryCachePolicy(…))`

| Option | Default | Effect |
|---|---|---|
| `ttl` | a minute | The net, when nobody writes what it read |
| `owned_by` | the tenant | Whose an answer is. `()` for data that is the same for all |
| `vary_by` | | Keys of the context the answer also depends on: a branch, a language |
| `stale_for`, `jitter`, `early_expiry` | none, 0.1, 1.0 | The old answer meanwhile, the spread, and how early it is recomputed |
| `depends_on` | | Aggregates it depends on and no repository read: one asked to another system |
| `max_bytes`, `wait_for_others` | 1 MB, two seconds | A larger answer is not stored; how long a caller waits for another's |

| On what it answers | |
|---|---|
| `.invalidate(Invoice)`, `.invalidate()` | The answers that read an invoice; all of this context's |
| `invalidate_on_commit(database, caching)` | The same, after each commit of that database |
| `.invalidated_by({InvoiceIssued: [Invoice]})` | A bus for a `Subscriber`: another process's events let go of answers here |
| `.depends_on(query)`, `.policies()` | What an answer depends on; what is cached |
| `.enabled = False` | Every query runs. For an incident |

A query that reads nothing through a repository and says no `depends_on` is answered and never stored:
nothing would let it go.

### Where it is, and how it goes

| Name | |
|---|---|
| `billing.cache.describe()` | Its store, whether the replicas share it, whether it is being bypassed, and its queries |
| `billing.store_context_in(store, cache=…)` | A store of its own for the cache: [context](../../core/context.md#store-selection) |
| `CacheOutcome` | What each call did, on its span and in the [metrics](../metrics.md): `HIT`, `COMPUTED`, `STALE`, `COALESCED`, `FALLBACK`, `BYPASSED`… |
| `KeyValueStoreContract`, `CodecContract`, `FreshnessContract` | Tests to inherit for a store, a codec or a policy of the project's (`sincpro_framework.test_environment.unit`) |

In this process each cache holds the ten thousand values that were used last. What a shared store holds
is for that store to bound.

## What it does not do

- **It is no place to keep something.** A value can go at any moment. What has to be there is stored in the
  database, or as a [session](../identity/sessions.md) or a [draft](../drafts.md) in the context.
- **It knows no write made elsewhere.** One made with SQL by hand, by another program or in memory is told
  with `invalidate`, or waits for the time to live.
- **It does not know what a function depends on.** The arguments, the owner and `vary_by` are the key. A
  function that also reads a setting answers the old one until its time passes.
- **It is not the [`QueryCache`](../analytics.md) of the analysis**, which holds the rows of a reading in
  this process.

[Facades](../../../sincpro_framework/data_layer/caching/entrypoint/facades.py) ·
[Queries](../../../sincpro_framework/data_layer/caching/services/query_caching.py) ·
[Tests](../../../tests/data_layer/caching/) · [Idempotency](idempotency.md) ·
[Execution context](../../core/context.md)
