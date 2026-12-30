"""Caching as infrastructure: the strategies a stored value is judged by, and what the framework
builds on them — on any `KeyValueStore` of `sincpro_framework.data_layer.store`.

    billing.cache.ttl(timedelta(minutes=5)).get_or_compute(key, compute, JsonCodec(Answer))
    billing.cache.queries(QueryBalance, QueryCachePolicy(...))    # a Query, by what it read

    @billing.feature(CommandCharge)
    @billing.idempotency                                          # a write that runs once per request
    class Charge(Feature): ...

    domain/          the vocabulary — the strategies (`Freshness`, `Validation`, `FailurePolicy`,
                     `Eviction`), the policies, the refusals
    adapters/        the records, the codec, the evictions, the observers, the `KeyEncoder`
    infrastructure/  the non-functional mechanics — one caller per key, bounded waits, the clock
    services/        the operations — `Cache`, `Idempotency`, `QueryCaching`
    entrypoint/      the facades a bus hands out (`bus.cache`, `bus.idempotency`, a
                     `ConfiguredCache`) and the bus mixin; they delegate to the services

A project takes the cache of its bus (`bus.cache`) or of the whole service (`cache`): in memory by
default, on the store the context is stored in, judged by the default strategies, declared with
decorators. Every store operation is on `KeyValueStore` alone; the store engines and `StoreBypass`, the
breaker of a store that does not answer, are the store's (`sincpro_framework.data_layer.store`). The
contract suites a strategy of a project's passes live in `sincpro_framework.test_environment.unit`.
Nothing here but `QueryCaching` knows about repositories.
"""

from sincpro_framework.data_layer.caching.domain.codec import Codec
from sincpro_framework.data_layer.caching.domain.eviction import Eviction
from sincpro_framework.data_layer.caching.domain.exceptions import (
    AlreadyInProgress,
    KeyReused,
)
from sincpro_framework.data_layer.caching.domain.failure import (
    FailSafe,
    FailurePolicy,
    Raise,
)
from sincpro_framework.data_layer.caching.domain.freshness import (
    NEVER,
    Freshness,
    Sliding,
    TimeToLive,
)
from sincpro_framework.data_layer.caching.domain.idempotency_records import (
    IdempotencyRecord,
    IdempotencyRecords,
    RecordState,
)
from sincpro_framework.data_layer.caching.domain.idempotent_command import (
    IDEMPOTENCY_KEY,
    IdempotentCommand,
)
from sincpro_framework.data_layer.caching.domain.observer import (
    CacheObserver,
    CacheOutcome,
    IdempotencyOutcome,
)
from sincpro_framework.data_layer.caching.domain.policies import (
    CachePolicy,
    IdempotencyPolicy,
    QueryCachePolicy,
)
from sincpro_framework.data_layer.caching.domain.validation import (
    ExternalVersion,
    Unconditional,
    Validation,
)
from sincpro_framework.data_layer.caching.entrypoint.facades import (
    CacheDescription,
    CacheFacade,
    ConfiguredCache,
    IdempotencyFacade,
)

__all__ = [
    "NEVER",
    "AlreadyInProgress",
    "CacheDescription",
    "CacheFacade",
    "ConfiguredCache",
    "CacheObserver",
    "CacheOutcome",
    "QueryCachePolicy",
    "Codec",
    "Eviction",
    "ExternalVersion",
    "FailSafe",
    "FailurePolicy",
    "Freshness",
    "IDEMPOTENCY_KEY",
    "IdempotencyFacade",
    "IdempotencyOutcome",
    "IdempotencyPolicy",
    "IdempotencyRecord",
    "IdempotencyRecords",
    "IdempotentCommand",
    "CachePolicy",
    "KeyReused",
    "Raise",
    "RecordState",
    "Sliding",
    "TimeToLive",
    "Unconditional",
    "Validation",
]
