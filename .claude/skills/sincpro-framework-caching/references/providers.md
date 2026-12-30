# Providers, contracts and shared runs

Deeper, in the framework repo: `docs/application_components/reliability/cache-idempotency.md` §"Providers".

## `KeyValueStore` — the six operations, and `replace`

`get_many`, `set`, `add` (atomic), `increment` (atomic), `delete`, `take` (atomic); `get` is
`get_many` of one key. Everything else — tag versions, single flight, idempotency claims — is built
on these, so a provider is these six. `replace(key, expected, value, ttl)` — write (or delete, with
`None`) only when the key holds `expected`, atomically — is what `Leases` renews and releases with;
it is not abstract, so a store of yours without it is still a store until a lease uses it.

| Provider | Import | Install |
|---|---|---|
| `InMemoryKeyValue(now=)` | `sincpro_framework.data_layer.store.adapters.in_memory` | none (standard library); one process only |
| `RedisKeyValue(client, prefix=)` | `sincpro_framework.data_layer.store.adapters.redis` | `sincpro-framework[redis]` (Valkey too; `take` needs Redis 6.2+) |
| `MemcachedKeyValue(client, prefix=)` | `sincpro_framework.data_layer.store.adapters.memcached` | `sincpro-framework[memcached]` (ttl in whole seconds) |

Every engine is exported from `sincpro_framework.data_layer.store` only, and none loads its
library until it is used: the extra is needed only by the project that builds one. The client is yours (pool, TLS, timeouts); `prefix`
lets several services share one server.

```python
import redis
from sincpro_framework.data_layer.store.adapters.redis import RedisKeyValue

STORE = RedisKeyValue(redis.Redis.from_url("redis://cache:6379/0"), prefix="billing:")
```

Build the store once per process, in the context's `infrastructure/`, and hand it to
`store_context_in(STORE)` — or to `billing.store_context_in(KeyValueContexts(STORE))` for one bounded
context —: its caches and its idempotency are stored there, each under its own name.

A store of yours proves itself with the contract the built-ins pass:

```python
from sincpro_framework.test_environment.unit import KeyValueStoreContract
from sincpro_framework.data_layer.store import KeyValueStore


class TestDictStore(KeyValueStoreContract):
    def make_store(self) -> KeyValueStore:
        return DictStore()

    def expire(self, store: KeyValueStore, seconds: float) -> None:
        import time
        time.sleep(seconds)
```

A codec, a freshness or an eviction of yours proves itself the same way, with
`CodecContract`, `FreshnessContract`, `EvictionContract` (`sincpro_framework.test_environment.unit`).

## Records for idempotency and the queue inbox

- `IdempotencyRecords` / `KeyValueRecords(store)` — where an idempotency claim and answer live.
- The queue entrypoint's inbox uses the same port (`QueueOptions` from
  `sincpro_framework.entrypoints.adapters.queue`, see `sincpro-framework-entrypoints`):
  `QueueOptions(inbox=KeyValueRecords(RedisKeyValue(...)))` across replicas, `inbox=None` off.
- A transactional `IdempotencyRecords` of yours proves itself with
  `sincpro_framework.test_environment.unit.IdempotencyRecordsContract`.

On a key-value store, "once" is best effort for a replica that dies between the use case and
`complete`. On records that commit inside the use case's own transaction, effects are exactly once
within that database.

## `KeyValueRuns` — crons across replicas

The record several cron replicas share: one of them runs each tick.

```python
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.entrypoints.adapters.cron.adapters.key_value_runs import KeyValueRuns

shared = InMemoryKeyValue()                   # RedisKeyValue(...) on real replicas
one, other = KeyValueRuns(shared), KeyValueRuns(shared)
tick = datetime(2026, 9, 27, 2, 0, tzinfo=UTC)
assert one.claim("close-books", tick) and not other.claim("close-books", tick)
```

## Not to be confused with

- `QueryCache` (`sincpro_framework.data_layer.data_analysis`) — the rows of a read held **in one process** for
  analysis (pandas/polars/DuckDB). `bus.cache.queries` is a Query's answer cached for its bus across
  replicas. Different things.
- `ManualClock` (`sincpro_framework.test_environment.unit`) — a clock for tests: `InMemoryKeyValue(now=clock.now)`,
  `billing.cache.now = clock.now` before its first call.
