"""`ContextStore`: the one place the context is saved outside the process — a flow to resume, a
session, a tenant's defaults, the process level every replica reads, and what the framework saves
beside them with a version: drafts and pipeline runs.

    store.save("tenant:acme", {"lang": "es", "plan": "pro"})
    store.save(f"session:{sid}", {"user_id": "ana"}, ttl=timedelta(hours=8))
    store.load("tenant:acme")   →  {"lang": "es", "plan": "pro"}       None when gone
    store.version("tenant:acme")   →  2                                    0 when never saved

    entry = store.save_entry("SINCPRO_ENTITY_DRAFT_CONTEXT:…:billing.Invoice%3A7", values, 0)
    store.save_entry(entry.key, newer, expected=entry.version)     EntryConflict if another came first
    store.list_entries("SINCPRO_ENTITY_DRAFT_CONTEXT:…")                the live ones of a folder

**Not a cache.** A cache stores what can be computed again; this stores what a flow *is*, written by
the flow and read by whoever continues it. Opt-in: by default a context travels with its message.

**One store, everything the context saves.** A project sets one — the process's memory
(`InMemoryContexts`), a Redis, Valkey or Memcached (`KeyValueContexts`), or a store of its own — and
drafts, pipeline runs and leases are saved there, with nothing else to set. Each is an *entry*: a key, its
values as JSON, a version won atomically and a TTL. A store that saves no entries says so when one
is asked of it.

**Beside it, on the same `KeyValueStore`** (`key_value_store()`): what is saved for the service
but is not what a flow is — leases, circuits, caches, idempotency records — each in a section
of its own. A cache is never an entry of the context; it lives where the context lives.

**A section on a store of its own.** Each component names its section (`StoreSection`) when it
asks where to save; the project may give any section a store apart — the cache on Memcached,
the interactions on the database, the notices on their own Redis — and every other section stays
on the one store:

    store_context_in(RedisKeyValue(redis), cache=MemcachedKeyValue(memcached))
"""

import json
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, TypedDict

from sincpro_framework.context.domain import exceptions
from sincpro_framework.data_layer.store import KeyValueStore, Leases
from sincpro_framework.sincpro_abstractions import DataTransferObject


class Entry(DataTransferObject):
    """One thing saved beside the contexts with a version: a draft, a pipeline run."""

    key: str
    values: dict[str, Any]
    """The values as JSON carries them — `"50.00"` for a decimal, ISO text for a date."""
    version: int
    """What the next save names as `expected`. Opaque, like an ETag: it never repeats for a key,
    and it is not a count of saves."""
    saved_at: datetime


def _readable(value: bytes) -> Any:
    """A stored value as a person reads it: JSON as what it says, anything else as its bytes."""
    try:
        return json.loads(value)
    except ValueError:
        return value


class ContextStore(ABC):
    """The port a project implements to store the context outside the process — contexts by key
    (`save`/`load`/`delete`/`version`), and versioned entries beside them (`save_entry`/
    `get_entry`/`delete_entry`/`list_entries`) for drafts and pipeline runs.

    Only the four context methods are required: a store that saves no entries, leases or
    key-value section still serves a context shared across replicas, and says what it lacks
    the moment a draft or a pipeline run asks for it — never at wiring time. Set for the
    process with `store_context_in(store)`, for one bus with `bus.store_context_in(store)`.
    """

    entry_ttl: timedelta | None = None
    """How long an entry lasts after its last save — none when the store does not say. What
    `find_problems` compares an interaction's deadline with."""

    @abstractmethod
    def save(self, key: str, values: Mapping[str, Any], ttl: timedelta | None = None) -> None:
        """`values` under `key`, replacing what was there, until `ttl` passes — forever without
        one. Each save moves the key's version."""

    @abstractmethod
    def load(self, key: str) -> dict[str, Any] | None:
        """What `key` holds, or `None` when nothing was saved or its time passed."""

    @abstractmethod
    def delete(self, key: str) -> None:
        """`key` is gone."""

    @abstractmethod
    def version(self, key: str) -> int:
        """How many times `key` was saved — what a reader compares to know it changed."""

    def change(
        self, key: str, changing: Callable[[dict[str, Any]], dict[str, Any]]
    ) -> dict[str, Any]:
        """Save what `changing` makes of the values under `key` — `{}` when there are none — and
        answer them: each change lands on the latest values, so two replicas writing two
        different names keep both.

            store.change("process:billing", lambda held: {**held, "plan": "pro"})
                ->  {"lang": "es", "maintenance": True, "plan": "pro"}

        A change that leaves the values as they were writes nothing and keeps the version. What
        is changed lasts until deleted — the levels that stay: the process, the global.

        Context: here, a read and a save — two replicas changing in the same instant can still
        lose one. A store that compares before it writes overrides it (`InMemoryContexts`,
        `KeyValueContexts`), and may run `changing` more than once.
        """
        held = self.load(key) or {}
        changed = changing(dict(held))
        if changed != held:
            self.save(key, changed)
        return changed

    def _saves_no_entries(self) -> exceptions.ProgrammingError:
        """The error an entry method of a store without entries raises — naming the store,
        what it lacks, and the two ways out."""
        return exceptions.ProgrammingError(
            f"{type(self).__name__} saves no entries — the drafts and pipeline runs the context "
            "saves: implement save_entry, get_entry, delete_entry and list_entries, or save the context "
            "in InMemoryContexts or KeyValueContexts"
        )

    def save_entry(self, key: str, values: Mapping[str, Any], expected: int) -> Entry:
        """`values` under `key` with a new version, when `expected` is the version there now —
        `0` when there is none; anything else raises `EntryConflict`. The TTL starts again."""
        raise self._saves_no_entries()

    def get_entry(self, key: str) -> Entry | None:
        """The live entry under `key`, or `None` when there is none, it was discarded or it
        expired."""
        raise self._saves_no_entries()

    def delete_entry(self, key: str) -> None:
        """Drop the entry under `key`, its version spent: a writer holding it cannot bring it
        back. One with none is not an error."""
        raise self._saves_no_entries()

    def list_entries(self, folder: str) -> list[str]:
        """The keys of the live entries in `folder` — everything before a key's last `:` — the
        most recently saved first."""
        raise self._saves_no_entries()

    def leases(self) -> Leases:
        """The leases saved beside the contexts — a name held by one owner at a time, by every
        replica that shares this store."""
        raise exceptions.ProgrammingError(
            f"{type(self).__name__} saves no leases: save the context in InMemoryContexts or "
            "KeyValueContexts, or implement leases()"
        )

    def key_value_store(self) -> KeyValueStore:
        """The `KeyValueStore` this store stands on — where what is saved beside the contexts
        lives: leases, circuits, caches, idempotency records, each in a section of its own.
        Not a context's entry: a cache is never what a flow *is*. The store its leases stand
        on, unless a store says otherwise."""
        return self.leases().store

    def contents(self) -> dict[str, Any]:
        """Everything saved here, by key — the contexts, the entries, the leases and every
        section of the key-value store it stands on: what a test or a person debugging reads
        to see what the components left. A value written as JSON reads as what it says.

            pagos.store(StoreSection.INTERACTIONS).contents()
                ->  {"sincpro:interaction:…:pagos.RevisarPago:P-1": {"state": {…}, …}, …}

        Read from `key_value_store().keys()`: a store on an engine that cannot list its keys
        says so.
        """
        store = self.key_value_store()
        names = store.keys()
        return {
            name: _readable(value)
            for name, value in zip(names, store.get_many(names), strict=True)
            if value is not None
        }

    def empty(self) -> None:
        """Delete everything saved here — where a test starts from, never something a running
        service does: every key of the key-value store it stands on goes, only its own
        prefix's on an engine that has one (`RedisKeyValue(redis, prefix="qa:")`)."""
        store = self.key_value_store()
        for name in store.keys():
            store.delete(name)


class StoreSection(StrEnum):
    """What a component saves beside the context — each a section a project may put on a store
    of its own (`store_context_in(store, cache=…, interactions=…)`); a section not named is saved
    on the one store.

    | Section | Saved there |
    |---|---|
    | `cache` | `bus.cache`, `Cache`, a Query's cached answers |
    | `idempotency` | `bus.idempotency`: the records of the writes that ran once |
    | `drafts` | the drafts of a form (`Edit`, `use_context().drafts()`) |
    | `sessions` | `use_context().sessions()` |
    | `interactions` | each interaction's state, who is present, its owners |
    | `pipelines` | the runs of a pipeline |
    | `notices` | where each change notice's topic stands (`use_context().notices()`) |
    | `leases` | `use_context().leases()`: a cron's tick, a lock |
    | `circuits` | the state of each circuit breaker |
    | `rate_limits` | the counters of each rate limit |
    | `auth` | revocations, refresh tokens, login attempts, one-time tokens, grants |
    | `objects` | object storage's publications and upload claims |
    """

    CACHE = "cache"
    IDEMPOTENCY = "idempotency"
    DRAFTS = "drafts"
    SESSIONS = "sessions"
    INTERACTIONS = "interactions"
    PIPELINES = "pipelines"
    NOTICES = "notices"
    LEASES = "leases"
    CIRCUITS = "circuits"
    RATE_LIMITS = "rate_limits"
    AUTH = "auth"
    OBJECTS = "objects"


class StoreSections(TypedDict, total=False):
    """The sections a project puts on a store of their own — the options of `store_context_in`,
    one per `StoreSection`, each a `KeyValueStore` or a `ContextStore` (its own `entry_ttl`).
    """

    cache: KeyValueStore | ContextStore
    idempotency: KeyValueStore | ContextStore
    drafts: KeyValueStore | ContextStore
    sessions: KeyValueStore | ContextStore
    interactions: KeyValueStore | ContextStore
    pipelines: KeyValueStore | ContextStore
    notices: KeyValueStore | ContextStore
    leases: KeyValueStore | ContextStore
    circuits: KeyValueStore | ContextStore
    rate_limits: KeyValueStore | ContextStore
    auth: KeyValueStore | ContextStore
    objects: KeyValueStore | ContextStore
