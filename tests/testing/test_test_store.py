"""A store read and emptied by its tests: the same contents on every engine, nothing left between
two tests in any cache or store of the process, and an engine that cannot list its keys left
alone."""

from datetime import timedelta

import fakeredis
import pytest

from sincpro_framework.context import ContextStore, InMemoryContexts, KeyValueContexts
from sincpro_framework.data_layer.caching import (
    Cache,
    CachePolicy,
    Idempotency,
    IdempotencyPolicy,
    JsonCodec,
)
from sincpro_framework.data_layer.store import (
    InMemoryKeyValue,
    MemcachedKeyValue,
    RedisKeyValue,
)
from sincpro_framework.testing import TestEnvironment, TestStore, exceptions


def _redis_contexts() -> ContextStore:
    return KeyValueContexts(RedisKeyValue(fakeredis.FakeRedis()))


@pytest.mark.parametrize("new_store", [InMemoryContexts, _redis_contexts])
def test_what_a_store_holds_reads_the_same_on_any_engine_and_empties_whole(new_store):
    store = new_store()
    store.save("tenant:acme", {"lang": "es"})
    store.save_entry("SINCPRO_ENTITY_DRAFT_CONTEXT:user=ana:billing.Invoice", {"total": 8}, 0)
    store.key_value_store().set("cache:rates:USD", b'{"rate": 6.96}')

    assert TestStore(store).contents() == {
        "tenant:acme": {"lang": "es"},
        "SINCPRO_ENTITY_DRAFT_CONTEXT:user=ana:billing.Invoice": {"total": 8},
        "cache:rates:USD": {"rate": 6.96},
    }
    TestStore(store).empty()
    assert TestStore(store).contents() == {}


@pytest.mark.parametrize("new_store", [InMemoryContexts, _redis_contexts])
def test_changing_what_a_store_was_read_to_hold_does_not_change_the_store(new_store):
    store = new_store()
    store.save("tenant:acme", {"langs": ["es"]})
    store.save_entry("DRAFT:invoice", {"lines": [1]}, 0)

    contents = TestStore(store).contents()
    contents["tenant:acme"]["langs"].append("en")
    contents["DRAFT:invoice"]["lines"].append(2)

    assert TestStore(store).contents() == {
        "tenant:acme": {"langs": ["es"]},
        "DRAFT:invoice": {"lines": [1]},
    }


def test_a_store_offers_nothing_that_empties_it():
    """Emptying is the testing layer's: a use case holding a store finds no such method."""
    for store in (InMemoryContexts(), _redis_contexts(), InMemoryKeyValue()):
        assert not hasattr(store, "empty")
        assert not hasattr(store, "contents")


def _asked_in_two_tests(environment: TestEnvironment, cache: Cache, policy: CachePolicy):
    """What the cache answers in one test and in the next, each computing its own value."""
    environment.prepare()
    answers = []
    for value in ("first", "second"):
        environment.begin_test()
        answers.append(cache.get_or_compute("USD", lambda: value, policy, JsonCodec(str)))
        environment.end_test()
    return answers


@pytest.mark.parametrize("kind", ["process", "own store", "shared store", "near"])
def test_no_cache_answers_a_test_with_what_another_one_cached(kind):
    redis = RedisKeyValue(fakeredis.FakeRedis())
    cache = {
        "process": lambda: Cache(),
        "own store": lambda: Cache(InMemoryKeyValue()),
        "shared store": lambda: Cache(redis),
        "near": lambda: Cache(redis),
    }[kind]()
    policy = CachePolicy(near=timedelta(minutes=5)) if kind == "near" else CachePolicy()

    environment = TestEnvironment(buses=[], stores=[redis])

    assert _asked_in_two_tests(environment, cache, policy) == ["first", "second"]


def test_no_idempotent_run_is_replayed_in_the_next_test():
    receipts = Idempotency(InMemoryKeyValue(), namespace="receipts")
    environment = TestEnvironment(buses=[])
    policy = IdempotencyPolicy(expires_after=timedelta(minutes=2))
    environment.prepare()
    issued = []
    for number in (1, 2):
        environment.begin_test()
        issued.append(receipts.run("P-1", lambda: number, policy, JsonCodec(int)))
        environment.end_test()

    assert issued == [1, 2]


def test_a_project_whose_store_cannot_be_listed_still_has_its_tests():
    pymemcache_test = pytest.importorskip("pymemcache.test.utils")
    store = MemcachedKeyValue(pymemcache_test.MockMemcacheClient())
    store.set("cache:USD", b"6.96")
    environment = TestEnvironment(buses=[], stores=[store])
    environment.prepare()

    environment.begin_test()
    environment.end_test()

    assert store.get("cache:USD") == b"6.96"
    with pytest.raises(exceptions.ProgrammingError, match="cannot list its keys"):
        TestStore(store).contents()
