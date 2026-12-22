"""`TestStore`: a store as its tests use it — what it holds, read back by key, and emptied — the
way `TestDatabase` is a database as its tests use it.

    drafts = TestStore(members.store(StoreSection.DRAFTS))
    drafts.contents()    ->  {"SINCPRO_ENTITY_DRAFT_CONTEXT:…:members.Member%3AM-1": {…}}
    drafts.empty()       refused without SINCPRO_TEST_TARGET

    empty_process_memory()    every cache and every in-memory store of this process

Context: a store a service runs on has no method that empties it or lists what everybody saved in
it: that is of no use to a use case and dangerous in one, so it exists only here. Emptying asks
first where it runs (`declared_test_target`), whoever calls it.

What a test leaves in this process's memory is held by objects no bus lists: a `Cache()` declared
in a module, the records a cache keeps decoded for `near`, the `InMemoryKeyValue` an
`Idempotency` stands on. They are found among the live objects of the process, so production
code registers nothing for its tests to find.
"""

import copy
import gc
import json
from typing import Any

from sincpro_framework.context import ContextStore, InMemoryContexts, KeyValueContexts
from sincpro_framework.data_layer.caching import Cache
from sincpro_framework.data_layer.store import InMemoryKeyValue, KeyValueStore
from sincpro_framework.testing.infrastructure.configuration import declared_test_target

KEPT_BETWEEN_TESTS = "sincpro:test_environment"
"""The keys no emptying deletes: what `sincpro_framework.test_environment` keeps of the test that is
running, which may share its store with the application."""


def _readable(value: bytes) -> Any:
    """A stored value as a person reads it: JSON as what it says, anything else as its bytes."""
    try:
        return json.loads(value)
    except ValueError:
        return value


def _copied(value: Any) -> Any:
    """A copy a test may change without changing the store; what cannot be copied — a live object
    a context holds — as it is."""
    try:
        return copy.deepcopy(value)
    except Exception:
        return value


def _empty_key_values(store: KeyValueStore) -> None:
    for name in store.keys():
        if KEPT_BETWEEN_TESTS not in name:
            store.delete(name)


class TestStore:
    """One store of the project — a `ContextStore` or a bare `KeyValueStore` — as its tests use
    it."""

    __test__ = False

    def __init__(self, store: ContextStore | KeyValueStore) -> None:
        self.store = store

    def _key_values(self) -> KeyValueStore:
        """The `KeyValueStore` underneath: where every section but the contexts lives."""
        if isinstance(self.store, ContextStore):
            return self.store.key_value_store()
        return self.store

    def _in_memory(self, store: InMemoryContexts) -> dict[str, Any]:
        """The contexts and the entries an `InMemoryContexts` holds beside its key-values."""
        contexts = {
            key: {name: _copied(value) for name, value in values.items()}
            for key in list(store._stored)
            if (values := store.load(key)) is not None
        }
        entries = {
            key: _copied(dict(entry.values)) for key, entry in store._entries.live().items()
        }
        return {**contexts, **entries}

    def _over_key_values(
        self, store: KeyValueContexts, held: dict[str, Any]
    ) -> dict[str, Any]:
        """`held` as `InMemoryContexts` would answer it: each context and each live entry by its
        own key, without the version counters and the slots an entry is written in — how they
        are stored, not what they say. Leases and other sections stay as they are written."""
        own, entries = f"{store.prefix}:", f"{store._entries.prefix}:"
        read: dict[str, Any] = {}
        for name, value in held.items():
            if name.startswith(entries) or (
                name.startswith(own) and name.endswith(":version")
            ):
                continue
            leased = name.startswith(store._leases.prefix)
            read[name if leased else name.removeprefix(own)] = value
        for key, entry in store._entries.live().items():
            read[key] = dict(entry.values)
        return read

    def contents(self) -> dict[str, Any]:
        """Everything the store holds, by key, under the same keys on every engine; a value
        written as JSON reads as what it says. An engine that cannot list its keys (Memcached,
        DynamoDB) says so.

            TestStore(payments.store(StoreSection.INTERACTIONS)).contents()
                ->  {"sincpro:interaction:…:payments.Review:P-1": {"state": {…}, …}}
        """
        key_values = self._key_values()
        names = key_values.keys()
        held = {
            name: _readable(value)
            for name, value in zip(names, key_values.get_many(names), strict=True)
            if value is not None
        }
        if isinstance(self.store, InMemoryContexts):
            return {**self._in_memory(self.store), **held}
        if isinstance(self.store, KeyValueContexts):
            return self._over_key_values(self.store, held)
        return held

    def delete(self, key: str) -> None:
        """What is under `key`, as `contents` names it, deleted: a context, an entry or a value."""
        if isinstance(self.store, ContextStore):
            self.store.delete(key)
            self.store.delete_entry(key)
        self._key_values().delete(key)

    def empty_keys(self) -> None:
        """What `empty` does, for who already asked where it runs."""
        _empty_key_values(self._key_values())
        if isinstance(self.store, InMemoryContexts):
            for key in self._in_memory(self.store):
                self.store.delete(key)
                self.store.delete_entry(key)

    def empty(self) -> None:
        """Everything the store holds deleted — on Redis every key under its own prefix, every
        key of that database when it has none. Refused without `SINCPRO_TEST_TARGET`."""
        declared_test_target()
        self.empty_keys()


def _and_its_subclasses(kind: type) -> set[type]:
    return {kind}.union(*(_and_its_subclasses(one) for one in kind.__subclasses__()))


def empty_process_memory() -> None:
    """Every `Cache` of this process without what it holds in memory, and every
    `InMemoryKeyValue` empty, whoever built them. Refused without `SINCPRO_TEST_TARGET`."""
    declared_test_target()
    stores, caches = _and_its_subclasses(InMemoryKeyValue), _and_its_subclasses(Cache)
    held_in_memory = stores | caches
    # By its type, never `isinstance`: that asks the object — a lazy proxy would load — and is
    # slow over the hundreds of thousands a process has.
    for found in [one for one in gc.get_objects() if type(one) in held_in_memory]:
        if type(found) in stores:
            _empty_key_values(found)
            continue
        for key in list(found._process._cached):
            found._process.forget(key)
        for key in list(found._near._held):
            found._near.forget(key)
