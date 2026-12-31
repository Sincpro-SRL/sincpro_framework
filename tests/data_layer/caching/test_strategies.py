"""The strategies a `Cache` is built from — `Freshness`, `Codec` — each held to its contract suite,
the bound of what it holds in this process, and the incidents each one is there for.
"""

import threading
from datetime import UTC, datetime, timedelta

import pytest

from sincpro_framework import DataTransferObject, exceptions
from sincpro_framework.data_layer.caching import CachePolicy, Sliding, TimeToLive
from sincpro_framework.data_layer.caching.adapters.json_codec import JsonCodec
from sincpro_framework.data_layer.caching.domain.codec import Codec
from sincpro_framework.data_layer.caching.domain.freshness import Freshness
from sincpro_framework.data_layer.caching.infrastructure.least_recently_used import (
    LeastRecentlyUsed,
)
from sincpro_framework.data_layer.caching.services.cache import Cache
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.test_environment.unit import (
    CodecContract,
    FreshnessContract,
    ManualClock,
)


class Tenant(DataTransferObject):
    name: str
    version: str


# Every built-in passes the suite a project's own does


class TestTimeToLive(FreshnessContract):
    def make_freshness(self) -> Freshness:
        return TimeToLive(
            ttl=timedelta(minutes=5),
            jitter=0.2,
            stale_for=timedelta(minutes=1),
            early_expiry=1.0,
        )


class TestTimeToLiveThatNeverExpires(FreshnessContract):
    def make_freshness(self) -> Freshness:
        return TimeToLive()


class TestSliding(FreshnessContract):
    def make_freshness(self) -> Freshness:
        return Sliding(idle_for=timedelta(minutes=10), at_most=timedelta(hours=1))


class TestJsonCodecOfADto(CodecContract):
    def make_codec(self) -> Codec[Tenant]:
        return JsonCodec(Tenant)

    def samples(self) -> list[Tenant]:
        return [Tenant(name="acme", version="v1"), Tenant(name="", version="ü")]

    def make_other_codec(self) -> Codec[object] | None:
        class TenantV2(DataTransferObject):
            name: str
            version: str
            plan: str

        return JsonCodec(TenantV2)


class TestJsonCodecOfAMapping(CodecContract):
    def make_codec(self) -> Codec[dict[str, int]]:
        return JsonCodec(dict[str, int])

    def samples(self) -> list[dict[str, int]]:
        return [{}, {"a": 1, "b": -2}]

    def foreign_bytes(self) -> list[bytes]:
        return [*super().foreign_bytes(), b'{"a": "not a number"}', b"[1, 2]"]


# Sliding: a value asked for keeps being served, one nobody asks for goes


def _cache(tier: str, clock: ManualClock) -> tuple[Cache, JsonCodec[Tenant] | None]:
    if tier == "process":
        return Cache(now=clock.now, random=lambda: 0.5), None
    return Cache(InMemoryKeyValue(now=clock.now), now=clock.now), JsonCodec(Tenant)


@pytest.mark.parametrize("tier", ["process", "memory"])
def test_a_sliding_value_asked_for_is_served_until_at_most_and_one_left_idle_goes(tier):
    """A session-like value: a user active every few minutes is never sent to the source
    again, one who left is — and a hot value is still recomputed after `at_most`."""
    clock = ManualClock(datetime(2026, 9, 29, 12, 0, tzinfo=UTC))
    cache, codec = _cache(tier, clock)
    policy = CachePolicy[Tenant](
        freshness=Sliding(idle_for=timedelta(minutes=10), at_most=timedelta(hours=1))
    )
    computed: list[str] = []

    def ask(key: str) -> Tenant:
        def compute() -> Tenant:
            computed.append(key)
            return Tenant(name=key, version="v1")

        return cache.get_or_compute(key, compute, policy, codec)

    ask("active")
    ask("idle")
    for _ in range(11):  # 55 minutes, a hit every 5
        clock.advance(minutes=5)
        ask("active")
    assert computed == ["active", "idle"]

    clock.advance(minutes=6)  # 61 minutes: past at_most, however active
    ask("active")
    ask("idle")  # 61 minutes idle

    assert computed == ["active", "idle", "active", "idle"]


# What this process holds is bounded


def test_the_process_tier_is_bounded_by_default():
    """An unbounded process tier is a memory leak: a pod killed days after a deploy."""
    assert Cache()._process._used.max_entries == 10_000


def test_the_process_tier_holds_no_more_than_its_bound_and_lets_go_of_the_least_used():
    cache = Cache(max_entries=3)
    computed: list[int] = []

    def ask(key: int) -> int:
        def compute() -> int:
            computed.append(key)
            return key

        return cache.get_or_compute(key, compute)

    for key in (1, 2, 3):
        ask(key)
    ask(1)  # 1 is used again: 2 is now the least recently used
    ask(4)
    assert len(cache._process._cached) == 3

    ask(1)
    ask(3)
    ask(2)  # evicted: computed again
    assert computed == [1, 2, 3, 4, 2]


def test_the_bound_holds_under_callers_racing_on_many_keys():
    cache = Cache(max_entries=20)

    def ask(start: int) -> None:
        for key in range(start, start + 200):
            cache.get_or_compute(key, lambda: key)

    threads = [threading.Thread(target=ask, args=(n * 1000,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(cache._process._cached) <= 20
    assert len(cache._process.flight._locks) <= 20 + 8  # an evicted key's lock goes with it


def test_what_is_let_go_of_was_held_and_is_told_once():
    """Callers racing on the keys of one cache: each key leaves once, and never more than the bound
    stays."""
    used = LeastRecentlyUsed(max_entries=5)
    admitted: list[str] = []
    let_go: list[str] = []
    lock = threading.Lock()

    def race(racer: int) -> None:
        for number in range(200):
            key = f"{racer}-{number}"
            gone = used.admitted(key)
            used.touched(key)
            with lock:
                admitted.append(key)
                let_go.extend(gone)

    threads = [threading.Thread(target=race, args=(racer,)) for racer in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(let_go) == len(set(let_go))
    assert len(set(admitted) - set(let_go)) <= 5


def test_a_key_forgotten_or_never_held_is_not_let_go_of():
    used = LeastRecentlyUsed(max_entries=2)
    used.admitted("forgotten")
    used.forgotten("forgotten")
    used.touched("never held")

    let_go = [one for number in range(5) for one in used.admitted(str(number))]

    assert let_go == ["0", "1", "2"]


def test_a_cache_that_would_hold_nothing_is_refused():
    with pytest.raises(exceptions.ProgrammingError, match="one value at least"):
        Cache(max_entries=0)
