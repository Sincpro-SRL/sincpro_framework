"""The Redis/Valkey and Memcached stores honour the same `KeyValueStore` contract as the one in
memory — driven by fakeredis and pymemcache's mock client, so no server is needed."""

import os
import socket
import time
import uuid
from datetime import timedelta

import fakeredis
import pytest
from pymemcache.client.base import PooledClient
from pymemcache.test.utils import MockMemcacheClient

from sincpro_framework import exceptions
from sincpro_framework.common.failures import refined_failure_kind
from sincpro_framework.data_layer.store import KeyValueStore
from sincpro_framework.data_layer.store.adapters.memcached import MemcachedKeyValue
from sincpro_framework.data_layer.store.adapters.redis import RedisKeyValue
from sincpro_framework.data_layer.store.domain import exceptions as store_exceptions
from sincpro_framework.test_environment.unit import KeyValueStoreContract


class TestRedisKeyValue(KeyValueStoreContract):
    def make_store(self) -> KeyValueStore:
        return RedisKeyValue(fakeredis.FakeRedis(), prefix="test:")

    def expire(self, store: KeyValueStore, seconds: float) -> None:
        """`seconds` pass for every key: what is left of each expiry, shortened — gone at zero."""
        assert isinstance(store, RedisKeyValue)
        for key in store.client.keys("*"):
            left = store.client.pttl(key)
            if left < 0:
                continue
            if left <= seconds * 1000:
                store.client.delete(key)
            else:
                store.client.pexpire(key, int(left - seconds * 1000))


class TestMemcachedKeyValue(KeyValueStoreContract):
    lists_keys = False

    def make_store(self) -> KeyValueStore:
        return MemcachedKeyValue(MockMemcacheClient(), prefix="test:")

    def expire(self, store: KeyValueStore, seconds: float) -> None:
        """`seconds` pass for every key: the mock keeps each one's moment of expiry, moved back."""
        assert isinstance(store, MemcachedKeyValue)
        contents = store.client._contents
        for key, (at, value, flags) in list(contents.items()):
            if at:
                contents[key] = (at - seconds, value, flags)

    @pytest.mark.skip(
        reason="pymemcache's MockMemcacheClient adds Python objects on incr, where memcached "
        "keeps decimal text; TestMemcachedKeyValueOnAServer runs it against a real one"
    )
    def test_increment_starts_at_one_and_counts_every_racer(self) -> None: ...

    @pytest.mark.skip(
        reason="pymemcache's MockMemcacheClient adds Python objects on incr, where memcached "
        "keeps decimal text; TestMemcachedKeyValueOnAServer runs it against a real one"
    )
    def test_a_counter_with_a_ttl_is_gone_after_it_and_one_without_keeps_its_own(
        self,
    ) -> None: ...

    @pytest.mark.skip(
        reason="pymemcache's MockMemcacheClient has no gets/cas; "
        "TestMemcachedKeyValueOnAServer runs take against a real one"
    )
    def test_take_answers_the_value_once_and_leaves_nothing(self) -> None: ...

    @pytest.mark.skip(
        reason="pymemcache's MockMemcacheClient has no gets/cas; "
        "TestMemcachedKeyValueOnAServer runs take against a real one"
    )
    def test_only_one_of_many_racing_takes_gets_the_value(self) -> None: ...

    @pytest.mark.skip(
        reason="pymemcache's MockMemcacheClient has no gets/cas; "
        "TestMemcachedKeyValueOnAServer runs replace against a real one"
    )
    def test_replace_writes_only_over_what_was_expected(self) -> None: ...

    @pytest.mark.skip(
        reason="pymemcache's MockMemcacheClient has no gets/cas; "
        "TestMemcachedKeyValueOnAServer runs replace against a real one"
    )
    def test_replace_with_none_deletes_only_what_was_expected(self) -> None: ...

    @pytest.mark.skip(
        reason="pymemcache's MockMemcacheClient has no gets/cas; "
        "TestMemcachedKeyValueOnAServer runs replace against a real one"
    )
    def test_only_one_of_many_racing_replaces_wins(self) -> None: ...

    @pytest.mark.skip(
        reason="pymemcache's MockMemcacheClient has no gets/cas; "
        "TestMemcachedKeyValueOnAServer runs replace against a real one"
    )
    def test_a_replaced_value_lives_for_its_own_ttl_and_an_expired_one_is_not_replaced(
        self,
    ) -> None: ...


def _memcached_server() -> str | None:
    address = os.environ.get("SINCPRO_TEST_MEMCACHED", "localhost:11211")
    host, port = address.split(":")
    try:
        socket.create_connection((host, int(port)), timeout=0.2).close()
    except OSError:
        return None
    return address


@pytest.mark.skipif(
    _memcached_server() is None, reason="no memcached at SINCPRO_TEST_MEMCACHED"
)
class TestMemcachedKeyValueOnAServer(KeyValueStoreContract):
    lists_keys = False

    def make_store(self) -> KeyValueStore:
        """Apart by its prefix, never by emptying the server: the tests of the other processes,
        and whatever else it holds, are on it too."""
        client = PooledClient(_memcached_server() or "", max_pool_size=32)
        return MemcachedKeyValue(client, prefix=f"test-{uuid.uuid4().hex}:")

    def expire(self, store: KeyValueStore, seconds: float) -> None:
        time.sleep(seconds + 1)


def test_a_prefix_keeps_two_services_on_one_server_apart():
    server = fakeredis.FakeRedis()
    billing, catalog = RedisKeyValue(server, "billing:"), RedisKeyValue(server, "catalog:")

    billing.set("k", b"billing")

    assert catalog.get("k") is None and billing.get("k") == b"billing"


def test_memcached_rounds_a_ttl_under_a_second_up_to_one():
    store = MemcachedKeyValue(MockMemcacheClient())

    store.set("short", b"1", ttl=timedelta(milliseconds=200))
    assert store.get("short") == b"1"


class _CasClient:
    """pymemcache's surface `take` uses, with `cas` losing on demand — the race a real server
    decides, played out without one."""

    def __init__(self, lose_cas: bool) -> None:
        self.values: dict[str, bytes] = {}
        self.lose_cas = lose_cas

    def set(self, key, value, expire=0, noreply=False):
        self.values[key] = value
        return True

    def gets(self, key):
        return (self.values.get(key), b"1") if key in self.values else (None, None)

    def cas(self, key, value, cas, expire=0, noreply=False):
        if self.lose_cas:
            return False
        self.values[key] = value
        if expire < 0:  # already expired: Memcached never answers it
            del self.values[key]
        return True

    def delete(self, key, noreply=False):
        self.values.pop(key, None)
        return True


def test_memcached_take_answers_the_value_to_the_caller_whose_cas_wins():
    store = MemcachedKeyValue(_CasClient(lose_cas=False))
    store.set("code", b"1")

    assert store.take("code") == b"1"
    assert store.take("code") is None


def test_memcached_take_answers_nothing_to_a_caller_whose_cas_lost():
    """Another caller spent the value between this one's `gets` and its `cas`."""
    store = MemcachedKeyValue(_CasClient(lose_cas=True))
    store.set("code", b"1")

    assert store.take("code") is None


class _ReadsInBetween(_CasClient):
    """Another caller reads the key right after each `cas`, before anything else is sent."""

    def __init__(self) -> None:
        super().__init__(lose_cas=False)
        self.read: list[bytes | None] = []

    def cas(self, key, value, cas, expire=0, noreply=False):
        written = super().cas(key, value, cas, expire, noreply)
        self.read.append(self.gets(key)[0])
        return written


def test_memcached_removes_a_value_in_one_step_nobody_reads_half_deleted():
    """A one-time code spent twice at once answered `b""` to the second caller: neither the code
    nor "already used"."""
    client = _ReadsInBetween()
    store = MemcachedKeyValue(client)
    store.set("code", b"1")
    store.set("lease", b"ana")

    assert store.take("code") == b"1"
    assert store.replace("lease", b"ana", None)

    assert client.read == [None, None]


class _DeadClient:
    """A client whose server is gone: every call fails the way a driver does."""

    def __getattr__(self, name: str):
        def call(*args, **kwargs):
            raise ConnectionRefusedError(111, "Connection refused")

        return call


@pytest.mark.parametrize(
    "store", [RedisKeyValue(_DeadClient()), MemcachedKeyValue(_DeadClient())]
)
def test_a_store_that_does_not_answer_is_unavailable_with_the_drivers_error_as_its_cause(
    store: KeyValueStore,
):
    with pytest.raises(store_exceptions.StoreUnavailable) as raised:
        store.get_many(["a"])

    assert refined_failure_kind(raised.value) is exceptions.FailureKind.UNAVAILABLE
    assert isinstance(raised.value.__cause__, ConnectionRefusedError)


def test_from_url_builds_a_client_that_fails_fast():
    store = RedisKeyValue.from_url("redis://localhost:1/0", prefix="billing:")
    kwargs = store.client.connection_pool.connection_kwargs

    started = time.monotonic()
    with pytest.raises(store_exceptions.StoreUnavailable):
        store.get("anything")

    assert kwargs["socket_timeout"] == kwargs["socket_connect_timeout"] == 0.5
    assert store.prefix == "billing:" and time.monotonic() - started < 2


def test_from_url_passes_every_other_option_and_lets_one_override_a_default():
    store = RedisKeyValue.from_url(
        "redis://localhost:1/0",
        timeout=timedelta(seconds=2),
        socket_timeout=5,
        client_name="billing",
    )
    kwargs = store.client.connection_pool.connection_kwargs

    assert kwargs["socket_connect_timeout"] == 2 and kwargs["socket_timeout"] == 5
    assert kwargs["client_name"] == "billing"
