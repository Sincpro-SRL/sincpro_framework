"""A cached value read without computing it, and one computed elsewhere stored (#480) — what a job
that takes minutes and the requests that never wait for it need.

What has to hold: a read computes nothing, takes no lead and waits for nobody; what one replica
stored another reads, under the key `get_or_compute` uses for the same owner; a value stored is
answered without computing, over whatever was there; a store that fails fails neither; a policy's
freshness and validation hold for both; two configured caches with a namespace each never share a
key.
"""

import threading
from datetime import UTC, datetime, timedelta

import fakeredis
import pytest

from sincpro_framework import BoundedContext, DataTransferObject
from sincpro_framework.context.adapters.stores import KeyValueContexts
from sincpro_framework.data_layer.caching import (
    CacheOutcome,
    CachePolicy,
    ExternalVersion,
    FailSafe,
    Sliding,
    TimeToLive,
)
from sincpro_framework.data_layer.caching.adapters.json_codec import JsonCodec
from sincpro_framework.data_layer.caching.domain import exceptions
from sincpro_framework.data_layer.caching.services.cache import Cache
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.data_layer.store.adapters.redis import RedisKeyValue
from sincpro_framework.test_environment.unit import ManualClock
from tests.data_layer.caching.counting_observer import CountingObserver
from tests.data_layer.caching.test_cache_resilience import FlakyStore

START = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)


class Merged(DataTransferObject):
    text: str


MERGED = JsonCodec(Merged)
MISSING = Merged(text="<nothing cached>")


def replica(server: fakeredis.FakeServer) -> BoundedContext:
    """One replica of the same service, on the Redis every one shares."""
    bus = BoundedContext("read-and-store", log_after_execution=False)
    bus.store_context_in(KeyValueContexts(RedisKeyValue(fakeredis.FakeRedis(server=server))))
    return bus


def never() -> Merged:
    raise AssertionError("nothing may be computed")


# --- by hand, across replicas ---------------------------------------------------------------


def test_what_a_job_of_one_replica_stores_the_requests_of_another_read():
    server = fakeredis.FakeServer()
    job = replica(server).cache.ttl(timedelta(days=30), owned_by=())
    requests = replica(server).cache.ttl(timedelta(days=30), owned_by=())

    assert requests.get("merge-1", MERGED) is None
    assert job.set("merge-1", Merged(text="one"), MERGED) is True

    assert requests.get("merge-1", MERGED) == Merged(text="one")
    assert requests.get_or_compute("merge-1", never, MERGED) == Merged(text="one")


def test_a_value_is_read_by_whom_it_was_stored_for_and_nobody_else():
    bus = replica(fakeredis.FakeServer())
    merges = bus.cache.ttl(timedelta(hours=1))

    with bus.context({"tenant_id": "acme"}):
        merges.set("k", Merged(text="acme's"), MERGED)
        assert merges.get("k", MERGED) == Merged(text="acme's")
    with bus.context({"tenant_id": "globex"}):
        assert merges.get("k", MERGED) is None


def test_storing_replaces_what_was_there_and_invalidating_removes_it():
    merges = replica(fakeredis.FakeServer()).cache.ttl(timedelta(hours=1))
    merges.get_or_compute("k", lambda: Merged(text="old"), MERGED)

    merges.set("k", Merged(text="new"), MERGED)
    assert merges.get("k", MERGED) == Merged(text="new")

    merges.invalidate("k", MERGED)
    assert merges.get("k", MERGED) is None


def test_a_default_tells_a_cached_none_from_nothing_cached():
    cache = BoundedContext("read-none", log_after_execution=False).cache.ttl(
        timedelta(hours=1)
    )
    cache.set("k", None)

    assert cache.get("k", default=MISSING) is None
    assert cache.get("other", default=MISSING) is MISSING


def test_two_configured_caches_share_a_key_unless_each_has_a_namespace():
    cache = BoundedContext("read-namespaces", log_after_execution=False).cache
    merges = cache.ttl(timedelta(days=30), namespace="merges")
    held_off = cache.ttl(timedelta(hours=6), namespace="held-off")

    held_off.set("merge-1", "the provider refused it")

    assert merges.get("merge-1") is None
    assert held_off.get("merge-1") == "the provider refused it"
    assert cache.ttl(timedelta(hours=6)).get("merge-1") is None


def test_a_function_handed_to_get_is_refused_rather_than_never_called():
    cache = BoundedContext("read-misuse", log_after_execution=False).cache.ttl(
        timedelta(hours=1)
    )

    with pytest.raises(exceptions.ProgrammingError, match="get_or_compute"):
        cache.get("k", never)  # type: ignore[arg-type]


# --- nothing computed, nobody waited for ----------------------------------------------------


def test_a_read_while_a_job_computes_answers_at_once_and_the_job_s_value_is_stored():
    cache: Cache = Cache(InMemoryKeyValue())
    policy = CachePolicy[Merged](wait_for_others=timedelta(seconds=30))
    computing, finish = threading.Event(), threading.Event()

    def compute() -> Merged:
        computing.set()
        assert finish.wait(5)
        return Merged(text="paid for")

    job = threading.Thread(target=cache.get_or_compute, args=("k", compute, policy, MERGED))
    job.start()
    assert computing.wait(5)
    # A read that waited for the job would deadlock here: it is let finish only afterwards.
    assert cache.get("k", policy, MERGED) is None
    finish.set()
    job.join(5)

    assert cache.get("k", policy, MERGED) == Merged(text="paid for")


def test_each_call_reports_what_it_did():
    observed = CountingObserver()
    cache = Cache(observer=observed)

    cache.get("k")
    cache.set("k", 1)
    cache.get("k")

    assert dict(observed.counts) == {
        ("", CacheOutcome.MISS): 1,
        ("", CacheOutcome.STORED): 1,
        ("", CacheOutcome.HIT): 1,
    }


# --- the policy holds -----------------------------------------------------------------------


def test_a_stored_value_lives_as_long_as_its_policy_says():
    clock = ManualClock(START)
    observed = CountingObserver()
    cache = Cache(now=clock.now, observer=observed)
    policy = CachePolicy[int](
        freshness=TimeToLive(
            ttl=timedelta(minutes=5), stale_for=timedelta(minutes=1), jitter=0
        )
    )
    cache.set("k", 1, policy)

    clock.advance(minutes=5, seconds=30)
    assert cache.get("k", policy) == 1  # past its ttl, inside its stale window
    assert observed.of(CacheOutcome.STALE) == 1
    clock.advance(minutes=1)
    assert cache.get("k", policy) is None


def test_reading_renews_a_sliding_value():
    clock = ManualClock(START)
    cache = Cache(now=clock.now)
    policy = CachePolicy[int](
        freshness=Sliding(idle_for=timedelta(minutes=10), at_most=timedelta(hours=1))
    )
    cache.set("k", 1, policy)

    for _ in range(4):
        clock.advance(minutes=8)
        assert cache.get("k", policy) == 1
    clock.advance(minutes=11)
    assert cache.get("k", policy) is None


def test_a_versioned_value_stored_for_a_version_is_not_read_once_the_source_moves():
    current = ["v1"]
    cache = BoundedContext("read-versioned", log_after_execution=False).cache.versioned(
        lambda key: current[0]
    )
    cache.set("k", "computed at v1")
    assert cache.get("k") == "computed at v1"

    current[0] = "v2"
    assert cache.get("k") is None


def test_a_value_computed_before_the_source_moved_is_stored_with_its_own_version():
    cache = Cache()
    policy = CachePolicy[dict[str, str]](
        validation=ExternalVersion(lambda: "v2", version_of=lambda value: value["version"])
    )
    cache.set("k", {"version": "v1"}, policy)

    assert cache.get("k", policy) is None


def test_a_version_that_cannot_be_asked_follows_the_failure_policy():
    down = [False]

    def current() -> str:
        if down[0]:
            raise ConnectionError("the registry is not answering")
        return "v1"

    cache = Cache()
    raising = CachePolicy[int](validation=ExternalVersion(current))
    failing_safe = CachePolicy[int](
        validation=ExternalVersion(current), failure=FailSafe(serve_for=timedelta(hours=1))
    )
    cache.set("raising", 1, raising)
    cache.set("safe", 2, failing_safe)
    down[0] = True

    with pytest.raises(ConnectionError):
        cache.get("raising", raising)
    assert cache.get("safe", failing_safe) == 2


# --- the store fails ------------------------------------------------------------------------


def test_a_store_that_fails_fails_neither_a_read_nor_a_write():
    clock = ManualClock(START)
    store = FlakyStore(clock)
    cache = Cache(store, now=clock.now)
    store.down = True

    assert cache.get("k", codec=MERGED) is None
    assert cache.bypassed
    assert cache.set("k", Merged(text="held here"), codec=MERGED) is True
    assert cache.get("k", codec=MERGED) == Merged(text="held here")

    store.down = False
    clock.advance(minutes=1)
    assert not cache.bypassed
    assert cache.get("k", codec=MERGED) is None  # it never reached the store


def test_a_write_the_store_refuses_is_held_in_this_process():
    clock = ManualClock(START)
    store = FlakyStore(clock)
    cache = Cache(store, now=clock.now)
    store.writes_down = True

    assert cache.set("k", Merged(text="held here"), codec=MERGED) is True
    assert cache.get("k", codec=MERGED) == Merged(text="held here")


def test_a_value_too_large_for_the_store_is_said_not_to_be_stored():
    cache = Cache(InMemoryKeyValue())
    small = CachePolicy[Merged](max_bytes=10)

    assert cache.set("k", Merged(text="x" * 100), small, MERGED) is False
    assert cache.get("k", small, MERGED) is None


def test_a_cache_switched_off_stores_and_reads_nothing():
    cache = Cache(enabled=False)

    assert cache.set("k", 1) is False
    assert cache.get("k", default=0) == 0


# --- what it says about itself --------------------------------------------------------------


def test_a_cache_says_where_it_caches_and_what():
    alone = BoundedContext("read-describe", log_after_execution=False).cache.describe()
    assert (alone.name, alone.shared, alone.bypassed) == ("read-describe", False, False)
    assert alone.queries == {}

    shared = replica(fakeredis.FakeServer()).cache.describe()
    assert (shared.store, shared.shared) == ("RedisKeyValue", True)
