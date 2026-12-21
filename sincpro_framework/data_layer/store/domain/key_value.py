"""`KeyValueStore`: the one protocol every store engine satisfies — six operations every store has,
and a seventh that compares before it writes.

    Redis / Valkey   MGET · SET PX · SET NX PX · INCR (+ PEXPIRE in MULTI) · DEL · GETDEL ·
                     WATCH + MULTI
    Memcached        get_multi · set · add · incr · delete · gets + cas · gets + cas
    DynamoDB         BatchGetItem · PutItem · conditional PutItem · UpdateItem ADD · DeleteItem ·
                     DeleteItem ReturnValues=ALL_OLD · conditional PutItem / DeleteItem
    a SQL table      SELECT ANY · upsert · INSERT ON CONFLICT DO NOTHING · UPDATE RETURNING ·
                     DELETE · DELETE RETURNING · UPDATE / DELETE … WHERE value = expected

`replace` is what a lease renews and releases with — "only if it is still mine". It is not
abstract: a store of a project's that has no way to compare and write is still a store, and says
so only when a lease asks it to. `touch` — a new expiry, the value untouched — is not abstract
either: by default it reads and replaces; every engine here has a command of its own.

Context: everything clever — keys, tag versions, early expiry, single-flight, idempotency, the
near cache, the context's entries — is built on these by the framework, so an engine is these six
and nothing else, and it proves itself with
`sincpro_framework.runtime.testing.KeyValueStoreContract`. `add`, `increment` and `take` are
atomic: they are what several replicas coordinate on. A `Protocol`, because there are many
engines and no consumer depends on one. An engine subclasses it, so it inherits `get`, `replace`
and `shared`: the framework calls those too, and a class that only matches the six operations
would fail where the cache asks `shared()`.
"""

from abc import abstractmethod
from datetime import timedelta
from typing import Protocol

from sincpro_framework.data_layer.store.domain import exceptions


class KeyValueStore(Protocol):
    """The protocol a key-value engine satisfies: six abstract operations, `replace` when the
    store can compare before it writes, `get` for free, and `shared` — true unless the engine
    lives in this process only.

        class TableKeyValue(KeyValueStore):
            def get_many(self, keys):
                return [self.table.read(key) for key in keys]
            ...
    """

    @abstractmethod
    def get_many(self, keys: list[str]) -> list[bytes | None]:
        """The values of `keys`, in that order, `None` for a key that is not there."""

    @abstractmethod
    def set(self, key: str, value: bytes, ttl: timedelta | None = None) -> None:
        """Store `value` under `key` — for `ttl`, or until deleted."""

    @abstractmethod
    def add(self, key: str, value: bytes, ttl: timedelta | None = None) -> bool:
        """Store `value` only when `key` is not there, atomically; `True` when it was written."""

    @abstractmethod
    def increment(self, key: str, ttl: timedelta | None = None) -> int:
        """Add one to the counter under `key`, atomically — a missing counter starts at 0 — and
        answer the new value. With `ttl` the counter lasts `ttl` from this increment, set with
        it; without, an expiry it had stays.

            store.increment("failures")                            ->  1
            store.increment("node:01J9:version", timedelta(hours=24))
                ->  2, gone 24 hours from now — never a counter left with no expiry"""

    @abstractmethod
    def delete(self, key: str) -> None:
        """Remove `key`; a key that is not there is not an error."""

    @abstractmethod
    def take(self, key: str) -> bytes | None:
        """Read `key` and remove it in one step, atomically — of many callers racing for one
        value, exactly one gets it. What a one-time code, a ticket or a claim is spent with.
        """

    def replace(
        self, key: str, expected: bytes, value: bytes | None, ttl: timedelta | None = None
    ) -> bool:
        """Write `value` under `key` — for `ttl`, or until deleted — only when `key` holds
        `expected` now, atomically; `None` deletes it. `True` when it was written: of many
        callers racing with the same `expected`, exactly one is."""
        raise exceptions.ProgrammingError(
            f"{type(self).__name__} cannot compare before it writes (replace): a lease needs a "
            "store that can — InMemoryKeyValue, RedisKeyValue, MemcachedKeyValue, DynamoKeyValue"
        )

    def get(self, key: str) -> bytes | None:
        """The value of one key, `None` when absent — `get_many` of one."""
        return self.get_many([key])[0]

    def touch(self, key: str, ttl: timedelta | None) -> bool:
        """Give `key` a new expiry — `ttl` from now, or none at all — without writing its value
        again; `False` when it is not there. What a sliding expiry renews with: a session kept
        while it is used.

            store.touch("session:9f", timedelta(days=30))   ->  True, 30 more days
            store.touch("session:9f", None)                 ->  True, until deleted
            store.touch("gone", timedelta(days=30))         ->  False

        Not abstract: by default the value is read and written back compared (`replace`), so a
        store that compares is enough; every engine here answers with its own command — Redis
        `PEXPIRE`/`PERSIST`, Memcached `touch`, a DynamoDB `UpdateItem`."""
        held = self.get(key)
        if held is None:
            return False
        return self.replace(key, held, held, ttl)

    def sweep_expired(self) -> int:
        """Delete every value past its expiry and answer how many — what a cron runs on an
        engine that keeps what expired until it is read again (a SQL table).

            DatabaseKeyValue(database, table).sweep_expired()   ->  1834
            RedisKeyValue(redis).sweep_expired()                ->  0, Redis expires by itself

        Not abstract: `0` by default — an expired value already reads as absent on every
        engine, and one that expires by itself has nothing to sweep."""
        return 0

    def shared(self) -> bool:
        """Whether other processes read what is written here — every engine but one in this
        process's memory. A component that stores objects rather than bytes when nothing
        leaves the process (`Cache` behind `bus.cache`) asks this.

            RedisKeyValue(redis).shared()   ->  True
            InMemoryKeyValue().shared()     ->  False
        """
        return True

    def keys(self, prefix: str = "") -> list[str]:
        """The live keys that start with `prefix` — what a test or a person debugging reads of
        a store, and what emptying it deletes.

            store.keys("sincpro:cache:")   ->  ["sincpro:cache:billing:rate:USD", …]

        Not abstract: an engine that cannot list its keys (Memcached) is still a store, and
        says so only when it is asked to list them. Redis and Valkey answer with `SCAN`, never
        `KEYS`: a large store keeps answering everybody else meanwhile.
        """
        raise exceptions.ProgrammingError(
            f"{type(self).__name__} cannot list its keys: read or empty this store with an "
            "engine that can (InMemoryKeyValue, RedisKeyValue, DatabaseKeyValue)"
        )
