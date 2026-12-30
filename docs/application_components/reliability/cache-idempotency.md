# Cache and idempotency

A cache reuses data within a freshness policy. Idempotency prevents an operation from repeating a business effect under a stable identity and supplies a recovery contract for its result. Both can use context-selected stores, but a cache miss and a missing idempotency record have different consequences.

Scope keys by the operation and the business identity or caller needed to avoid collisions. Choose TTL and invalidation deliberately. For writes that must remember their result atomically, examine the transaction-backed records option and the actual repository unit of work.

## What happens when the response disappears after commit?

Consider a payment request whose database transaction succeeds just before the connection
closes. The client sees a timeout. It cannot tell whether sending the request again will
create a second payment. A cache of successful responses leaves a vulnerable interval if
the payment commits before the response is cached.

For a database-backed write, the transaction-backed records implementation lets the write
and its replayable answer commit together. A retry with the same identity can recover the
answer. If completing the answer fails inside the unit, the write rolls back. A duplicate
arriving while the first attempt still holds the claim can be refused. Pick a retention
period that covers the client's retry window: once the answer expires, the caller cannot
rely on replay. An external payment processor has its own commit boundary; transmitting
the same logical payment requires the recovery contract of that processor as well.

Contrast a cached exchange rate. Losing that entry costs another lookup. Losing the only
record of whether a payment ran changes what the caller can safely do next. That difference
determines which mechanism belongs in the use case.

[Transaction-backed idempotency tests](../../../tests/data_layer/orm/test_idempotency_records.py)

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### Start with the bus-level facades

Use this sequence to see the effect of cache ownership, a stable idempotency key and the context’s inherited backing store. The in-memory and simulated Redis examples verify composition.

```python
from datetime import date, timedelta
from decimal import Decimal

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.data_layer.caching import CacheFacade, JsonCodec

payments = UseFramework("simple-payments", log_after_execution=False)
asked_rates: list[str] = []


@payments.cache                                             # a minute
def exchange_rate(currency: str, day: date) -> Decimal:
    asked_rates.append(currency)
    return Decimal("6.96")


@payments.cache.ttl(timedelta(minutes=10), vary_by="language")    # a configured cache, by name
def product_names(category: str) -> list[str]:
    return ["Producto"]


@payments.cache.sliding(timedelta(minutes=30), timedelta(hours=8))   # while it is still asked for
def session_limits(user: str) -> dict[str, int]:
    return {"daily": 1000}


@payments.cache.ttl(timedelta(minutes=5), fail_safe=timedelta(hours=1))   # the last good one
def bank_holidays(year: int) -> list[str]:                                # while the source fails
    return ["2026-08-06"]


assert exchange_rate("USD", date(2026, 10, 24)) == exchange_rate("USD", date(2026, 10, 24))
assert asked_rates == ["USD"]
exchange_rate.invalidate("USD", date(2026, 10, 24))             # here and on every replica


class SiatClient:                                           # an adapter: handed the facade,
    def __init__(self, cache: CacheFacade) -> None:         # it never imports a bus
        self.products = cache.ttl(timedelta(hours=1))

    def products_of(self, nit: str) -> list[str]:
        return self.products.get_or_compute(
            ("products", nit), lambda: self.soap(nit), JsonCodec(list[str])
        )

    def soap(self, nit: str) -> list[str]:
        return ["P-1"]


payments.add_dependency("siat", SiatClient(payments.cache))   # infrastructure/dependencies.py


class CommandPay(DataTransferObject):
    request_id: str
    amount: int

    def idempotency_key(self) -> str:                       # what identifies one request
        return self.request_id


class ResponsePay(DataTransferObject):
    payment_id: str


paid: list[str] = []


@payments.feature(CommandPay)
@payments.idempotency                                       # once per request, replayed a day
class Pay(Feature):
    def execute(self, dto: CommandPay) -> ResponsePay:
        paid.append(dto.request_id)
        return ResponsePay(payment_id=f"pay-{len(paid)}")


first = payments(CommandPay(request_id="r-1", amount=10), ResponsePay)
again = payments(CommandPay(request_id="r-1", amount=10), ResponsePay)
assert first == again and paid == ["r-1"]
```

```python
import fakeredis

from sincpro_framework.context import KeyValueContexts, store_context_in
from sincpro_framework.data_layer.store import RedisKeyValue

shared = RedisKeyValue(fakeredis.FakeRedis())               # RedisKeyValue(redis.Redis.from_url(...))
store_context_in(shared)                                     # the whole service: every bus with none

assert payments.store().key_value_store() is shared       # payments now writes to that Redis
billing_redis = RedisKeyValue(fakeredis.FakeRedis())
own = UseFramework("simple-billing", log_after_execution=False)
own.store_context_in(KeyValueContexts(billing_redis))          # a bounded context with a Redis of its own
assert own.store().key_value_store() is billing_redis
```

### Vary cached values by input, owner or version

Decide whether two callers are entitled to the same cached value. A shared cache entry needs a shared semantic scope. The sequence also shows preview and write attempts sharing a command vocabulary without claiming the same write outcome during preview.

```python
from datetime import UTC, datetime

from sincpro_framework.data_layer.caching import CachePolicy, IdempotencyOutcome
from sincpro_framework.test_environment.unit import ManualClock

decoded: list[str] = []


@payments.cache.ttl(timedelta(minutes=10), near=timedelta(seconds=30), owned_by=())
def schema(database: str) -> dict[str, str]:                 # big, the same for every caller
    decoded.append(database)
    return {"invoice": "account.move"}


schema("odoo-acme")
with payments.context({"tenant_id": "acme", "user_id": "ana"}):
    schema("odoo-acme")                                      # nobody's, read from this process
assert decoded == ["odoo-acme"]

versions = {"token-a": "v1"}


@payments.cache.versioned(lambda token: versions[token])    # the version of each token
def connection_of(token: str) -> list[str]:
    return [f"conn@{versions[token]}"]


assert connection_of("token-a") == ["conn@v1"]
versions["token-a"] = "v2"
assert connection_of("token-a") == ["conn@v2"]

clock = ManualClock(datetime(2026, 10, 26, 12, 0, tzinfo=UTC))
payments.cache.now = clock.now                               # a test's own time

charge = CommandPay(request_id="r-2", amount=10)
assert payments.idempotency.completed(charge) is False       # confirming writes
with payments.idempotency.outcomes() as seen:
    payments(charge, ResponsePay)
assert seen == [IdempotencyOutcome.CLAIMED]
assert payments.idempotency.completed(charge) is True        # confirming again replays
```

```python
from sincpro_framework import DataTransferObject, DryRunnable, Feature, Preview


class WriteCommand(DryRunnable):
    dry_run: bool = True                                     # previewed unless said otherwise


class CommandRefund(WriteCommand):
    request_id: str
    amount: int


class ResponseRefund(DataTransferObject):
    refunded: int


refunds = payments.fresh()
refunds.idempotency.declare_for(WriteCommand, expires_after=timedelta(minutes=2))
refunded: list[int] = []


@refunds.feature(CommandRefund)
class Refund(Feature):                                       # declares nothing itself
    def execute(self, dto: CommandRefund) -> ResponseRefund | Preview:
        if dto.dry_run:
            return Preview(text=f"Refund {dto.amount}")       # never claimed, never stored
        refunded.append(dto.amount)
        return ResponseRefund(refunded=dto.amount)


with refunds.context({"tenant_id": "acme", "user_id": "ana"}):
    with refunds.idempotency.outcomes() as seen:
        refunds(CommandRefund(request_id="f-1", amount=5))                # a dry run
    assert seen == []
    refunds(CommandRefund(request_id="f-1", amount=5, dry_run=False))
    refunds(CommandRefund(request_id="f-1", amount=5, dry_run=False))     # replayed
assert refunded == [5]
```

### Read what a background job computed

Some values take minutes or cost money: a model call, a report. The request must answer now with
what there is, and one job computes the value for every replica. `get` reads and computes
nothing; `set` stores what was computed elsewhere. `get_or_compute` does not fit here: it would
make the request wait for the job.

```python
class Merged(DataTransferObject):
    text: str


MERGED = JsonCodec(Merged)
reports = UseFramework("reports", log_after_execution=False)
merges = reports.cache.ttl(timedelta(days=30), owned_by=(), namespace="merges")
held_off = reports.cache.ttl(timedelta(hours=6), owned_by=(), namespace="held-off")


def text_of(key: str) -> str:                                # a request: never waits
    merged = merges.get(key, MERGED)
    return "the parts, one after another" if merged is None else merged.text


def merge(key: str) -> None:                                 # the job, on any replica
    if held_off.get(key) is not None:
        return
    merges.set(key, Merged(text="one text"), MERGED)


assert text_of("k-1") == "the parts, one after another"
merge("k-1")
assert text_of("k-1") == "one text"
held_off.set("k-2", "the provider refused it")                # not tried again for six hours
merge("k-2")
assert merges.get("k-2", MERGED) is None
```

- Two configured caches of one facade that use the same keys need a `namespace` each; without one
  they share the value.
- On a shared store, name the codec in `get` and `set` alike. Without one the value stays in this
  process, and the log says so.
- A cached `None` is told from nothing cached with `default=`.
- `set` answers whether the value was stored: one larger than `max_bytes` is not.
- While the store is down, both work on this process and nothing raises. `invalidate` does raise.
- A `versioned` cache stamps the value with the version of the moment it is stored. When the job
  began before the source moved, give `version_of`, or put the version in the key.

`reports.cache.describe()` says where a bounded context caches now, whether replicas share it,
whether its store is being bypassed, and which Queries it answers.

### Keep cache policy outside the query implementation

The query computes the balance using repositories. The surrounding composition decides whether this answer is worth caching.

```python
from dataclasses import dataclass
from datetime import timedelta

from sincpro_framework import ApplicationService, DataTransferObject, UseFramework
from sincpro_framework.ddd import Criteria, Entity
from sincpro_framework.data_layer.repositories import MemoryRepository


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
billing = UseFramework("billing", log_after_execution=False)
billing.add_dependency("repository", repository)
computed: list[str] = []


@billing.app_service(QueryBalance)
class Balance(ApplicationService):
    def execute(self, dto: QueryBalance) -> ResponseBalance:
        computed.append(dto.customer_id)
        customer = self.repository.get(Customer, dto.customer_id)
        invoices = self.repository.fetch_all(
            Invoice,
            Criteria.model_validate({"selection": {"field": "customer_id", "operator": "=", "value": dto.customer_id}}),
        )
        return ResponseBalance(customer=customer.name, balance=sum(one.total for one in invoices))
```

### Register query caching at composition time

A repeated call in the same tenant can reuse the answer. Query identity and caller-sensitive dimensions determine the reuse boundary.

```python
from sincpro_framework.data_layer.caching import QueryCachePolicy, QueryCaching
from sincpro_framework.data_layer.store import InMemoryKeyValue

caching = QueryCaching(InMemoryKeyValue(), sensitive=("user_id",))
caching.on(billing, QueryBalance, QueryCachePolicy(ttl=timedelta(minutes=5)))

with billing.context({"tenant_id": "acme"}):
    first = billing(QueryBalance(customer_id="c1"), ResponseBalance)
    again = billing(QueryBalance(customer_id="c1"), ResponseBalance)

assert first == again == ResponseBalance(customer="Ana", balance=100)
assert computed == ["c1"]
assert caching.depends_on(QueryBalance(customer_id="c1")) == set()  # partitioned by tenant: asked outside it
```

### Invalidate an answer after its dependencies change

The example explicitly invalidates the invoice dependency. When wiring automatic invalidation, verify that it runs after the relevant write commits and uses the same namespace.

```python
with billing.context({"tenant_id": "acme"}):
    repository.save(Invoice(id="i2", customer_id="c1", total=50))
    caching.invalidate(Invoice)  # Explicit invalidation for this example.
    assert billing(QueryBalance(customer_id="c1"), ResponseBalance).balance == 150

assert computed == ["c1", "c1"]
```

### Choose the freshness and refresh policy

TTL bounds ordinary reuse. A stale window or early refresh changes what callers can observe during recomputation. Set these values according to the query’s freshness budget.

```python
policy = QueryCachePolicy(
    ttl=timedelta(minutes=5),            # the safety net — invalidation is the mechanism
    jitter=0.1,                          # spread ±10 %, so answers cached together expire apart
    stale_for=timedelta(minutes=1),      # served past the ttl while one caller recomputes
    early_expiry=1.0,                    # XFetch: recompute early, likelier as expiry nears
    wait_for_others=timedelta(seconds=2),
)
```

### Partition a shared store and bypass caching when needed

Separate namespaces keep invalidation within the intended boundary. Bypassing is useful when comparing cached behavior with the underlying query.

```python
shared = InMemoryKeyValue()
billing_cache = QueryCaching(shared, namespace="billing")
catalog_cache = QueryCaching(shared, namespace="catalog")
billing_cache.invalidate()  # billing's answers only; catalog's stay
billing_cache.enabled = False  # every billing query runs its use case, nothing cached

assert [name.rsplit(".", 1)[-1] for name in caching.policies()] == ["QueryBalance"]
```

### Cache an adapter value without a bus query

This is appropriate when the reused item belongs to a provider adapter or a computation rather than an application query. Choose the serialization and ownership for that value.

```python
from sincpro_framework.data_layer.caching import Cache, ExternalVersion, JsonCodec, CachePolicy


class Tenant(DataTransferObject):
    name: str
    version: str


class Registry:
    """Another system: resolving is the expensive call, its version the cheap one."""

    def __init__(self) -> None:
        self.version = "v1"
        self.resolved: list[str] = []

    def resolve(self, token: str) -> Tenant:
        self.resolved.append(token)
        return Tenant(name=f"tenant-of-{token}", version=self.version)

    def current_version(self) -> str:
        return self.version


def version_of(tenant: Tenant) -> str:
    return tenant.version


registry = Registry()
tenants = Cache()  # no store: objects in this process, never encoded
by_version = CachePolicy[Tenant](
    validation=ExternalVersion(
        registry.current_version, version_of=version_of, trusted_for=timedelta(minutes=5)
    )
)


def tenant_of(token: str) -> Tenant:
    return tenants.get_or_compute(("tenant", token), lambda: registry.resolve(token), by_version)


assert tenant_of("tok") == tenant_of("tok")
assert registry.resolved == ["tok"]
```

```python
from sincpro_framework.data_layer.caching import TimeToLive

catalogs = Cache(InMemoryKeyValue(), namespace="catalog")   # RedisKeyValue(...) on replicas
five_minutes = CachePolicy[Tenant](
    freshness=TimeToLive(ttl=timedelta(minutes=5), jitter=0.1, stale_for=timedelta(minutes=1))
)
shared = catalogs.get_or_compute(
    ("catalog", "acme"), lambda: registry.resolve("acme"), five_minutes, JsonCodec(Tenant)
)
catalogs.invalidate(("catalog", "acme"), JsonCodec(Tenant))      # here and on every replica
```

### Select fixed or sliding expiry

Decide whether recent reads should extend the value’s lifetime. An often-read stale value is a different failure mode from frequent recomputation.

```python
from datetime import UTC, datetime

from sincpro_framework.data_layer.caching import CacheOutcome, CountingObserver, FailSafe, Sliding
from sincpro_framework.test_environment.unit import ManualClock

clock = ManualClock(datetime(2026, 9, 29, 12, 0, tzinfo=UTC))
observed = CountingObserver()
sessions = Cache(now=clock.now, namespace="sessions", observer=observed)
while_active = CachePolicy[Tenant](
    freshness=Sliding(idle_for=timedelta(minutes=10), at_most=timedelta(hours=1))
)

opened: list[str] = []


def session_of(token: str) -> Tenant:
    opened.append(token)
    return Tenant(name=f"session-of-{token}", version="v1")


for _ in range(6):                    # a hit every 5 minutes: never sent to the source again
    sessions.get_or_compute(("session", "tok"), lambda: session_of("tok"), while_active)
    clock.advance(minutes=5)

assert opened == ["tok"]
```

### Choose an explicit stale fallback

Use fallback data only for operations that can tolerate the chosen age. A current balance used to authorize a write can have a different policy from an informational display.

```python
class DownRegistry(Registry):
    def resolve(self, token: str) -> Tenant:
        if self.version == "down":
            raise ConnectionError("the registry is not answering")
        return super().resolve(token)


flaky = DownRegistry()
fail_safe = CachePolicy[Tenant](
    freshness=TimeToLive(ttl=timedelta(minutes=5)),
    failure=FailSafe(serve_for=timedelta(hours=1), errors=[ConnectionError, TimeoutError]),
)
guarded = Cache(now=clock.now, namespace="tenants", observer=observed)
before = guarded.get_or_compute("acme", lambda: flaky.resolve("acme"), fail_safe)

flaky.version = "down"
clock.advance(minutes=6)
during = guarded.get_or_compute("acme", lambda: flaky.resolve("acme"), fail_safe)

assert during == before
assert observed.of(CacheOutcome.FALLBACK, "tenants") == 1
```

### Treat cache availability and memory limits as policy

Check bypass and the process-local tier separately. A cache outage changes load and latency even when the query can still reach its source.

```python
from sincpro_framework.data_layer.caching import Lru

bounded = Cache(eviction=Lru(max_entries=2))
for customer in ("c1", "c2", "c3"):
    bounded.get_or_compute(("balance", customer), lambda: 0)

assert len(bounded._process._cached) == 2           # c1, the least recently used, went
```

### Replay a completed command outcome

The caller must carry a stable operation key across attempts. A retry with different business input is a conflict in that identity and should be diagnosed explicitly.

```python
from sincpro_framework import Feature, UseFramework
from sincpro_framework.data_layer.caching import Idempotency, IdempotencyPolicy
from sincpro_framework.data_layer.caching.domain import exceptions


class CommandIssueReceipt(DataTransferObject):
    request_id: str
    total: int

    def idempotency_key(self) -> str:         # the Command says what identifies one request
        return self.request_id


class ResponseIssueReceipt(DataTransferObject):
    number: int


receipts = UseFramework("receipts", log_after_execution=False)
idempotency = Idempotency(InMemoryKeyValue())                # RedisKeyValue(...) on replicas
issued: list[int] = []


@receipts.feature(CommandIssueReceipt)
@idempotency.once(
    expires_after=timedelta(minutes=2),       # a transport retry, not a person on purpose
    in_progress_for=timedelta(minutes=1),     # a claim left by a dead replica expires
    wait_for_completion=timedelta(seconds=5), # a duplicate mid-run waits for the answer
    vary_by="pos_id",                      # beside the tenant and the user, always in the key
)
class IssueReceipt(Feature):
    def execute(self, dto: CommandIssueReceipt) -> ResponseIssueReceipt:
        issued.append(dto.total)
        return ResponseIssueReceipt(number=len(issued))


with receipts.context({"tenant_id": "acme"}):
    first = receipts(CommandIssueReceipt(request_id="r-1", total=10), ResponseIssueReceipt)
    retry = receipts(CommandIssueReceipt(request_id="r-1", total=10), ResponseIssueReceipt)
    try:
        receipts(CommandIssueReceipt(request_id="r-1", total=99), ResponseIssueReceipt)
    except exceptions.KeyReused:
        pass

assert first == retry and issued == [10]
```

### Commit the result and business rows in one database unit

The repository and `DatabaseIdempotencyRecords` below use the same database. The assertions check that a retry replays the answer and the receipt table contains one row. An external HTTP call or broker side effect would need its own recovery contract.

```python
from sqlalchemy import Column, Integer
from sqlalchemy.orm import registry

from sincpro_framework.data_layer.orm import (
    Database,
    DatabaseIdempotencyRecords,
    Repository,
    map_aggregates,
    template_table,
)


@dataclass
class Receipt(Entity):
    total: int = 0


books = registry()
receipt_table = template_table.entity_table(
    "receipt", books.metadata, Column("total", Integer, nullable=False)
)
records_table = template_table.idempotency_table("idempotency", books.metadata)  # in its migrations
map_aggregates(books, {Receipt: receipt_table})
database = Database("sqlite://")
books.metadata.create_all(database.engine)

ledger = UseFramework("ledger", log_after_execution=False)
ledger.add_dependency("repository", Repository(database))
records = DatabaseIdempotencyRecords(database, records_table)


@ledger.feature(CommandIssueReceipt)
@ledger.idempotency.exactly_once(records)
class IssueLedgerReceipt(Feature):
    def execute(self, dto: CommandIssueReceipt) -> ResponseIssueReceipt:
        with self.repository.context() as unit:            # joins the unit the records opened
            unit.save(Receipt(total=dto.total))
        return ResponseIssueReceipt(number=self.repository.count(Receipt).value)


written = ledger(CommandIssueReceipt(request_id="r-9", total=10), ResponseIssueReceipt)
replayed = ledger(CommandIssueReceipt(request_id="r-9", total=10), ResponseIssueReceipt)
assert written == replayed and Repository(database).count(Receipt).value == 1
```

### Verify a key–value adapter against the contract

Run the contract for the adapter your application installs. An in-memory example can demonstrate an API and a key scheme, while a distributed deployment needs its own conflict and outage tests.

```python
from sincpro_framework.test_environment.unit import KeyValueStoreContract
from sincpro_framework.data_layer.store import KeyValueStore


class DictStore(InMemoryKeyValue):
    """A store of yours: here the one in memory, standing in for DynamoDB or a table."""


class TestDictStore(KeyValueStoreContract):
    def make_store(self) -> KeyValueStore:
        return DictStore()

    def expire(self, store: KeyValueStore, seconds: float) -> None:
        import time

        time.sleep(seconds)
```

```python
from sincpro_framework.data_layer.caching import Eviction, Freshness, Unbounded
from sincpro_framework.test_environment.unit import CodecContract, EvictionContract, FreshnessContract


class TestTenantCodec(CodecContract):
    def make_codec(self) -> JsonCodec[Tenant]:
        return JsonCodec(Tenant)

    def samples(self) -> list[Tenant]:
        return [Tenant(name="acme", version="v1")]


class TestSessions(FreshnessContract):
    def make_freshness(self) -> Freshness:
        return Sliding(idle_for=timedelta(minutes=10), at_most=timedelta(hours=1))


class TestFewKeys(EvictionContract):
    bound = None                      # unbounded: the bound test holds trivially

    def make_eviction(self) -> Eviction:
        return Unbounded()
```

```python
from datetime import UTC, datetime

from sincpro_framework.entrypoints.adapters.cron import KeyValueRuns

shared = InMemoryKeyValue()                   # RedisKeyValue(...) on real replicas
one, other = KeyValueRuns(shared), KeyValueRuns(shared)
tick = datetime(2026, 9, 27, 2, 0, tzinfo=UTC)
assert one.claim("close-books", tick) and not other.claim("close-books", tick)
```
