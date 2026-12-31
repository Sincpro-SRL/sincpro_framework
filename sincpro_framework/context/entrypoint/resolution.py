"""Where the service saves what it saves beside the contexts — leases, circuits, caches,
idempotency records — and the one line that puts it all on a store every replica shares.

    store_context_in(RedisKeyValue(redis))     the whole service: every bus with no store of its own
    store_context_in(KeyValueContexts(...))    the same, with a codec or a prefix of its own
    store_context_in(RedisKeyValue(redis), cache=MemcachedKeyValue(mc))    the cache apart

**The context decides which store is used, by being handed one.** With nothing set, it is this
process's memory; `store_context_in` makes it a store the replicas share — the same as
`use_context().root.set(ContextStore, ...)`, read in one line. A bounded context with a store of
its own says so on its bus (`billing.store_context_in(...)`), and what it saves goes there
instead. The context's rule stands: sharing is said in code, never turned on by an environment
variable.

The components ask here, each naming its section (`StoreSection`), not each in its own way:

    current_store(section)      the running context's: the bus in play, else the process,
                                else memory — the section's store where one is named
    process_store(section)      the process's, else memory
    key_value_store_of(store)   the `KeyValueStore` a `ContextStore` stands on — a store of a
                                project's own that has none is answered by this process's
                                memory, said once, never a failed call
"""

from collections.abc import Mapping
from typing import Any, Unpack, cast

from sincpro_framework.context.adapters.stores import KeyValueContexts, in_memory_contexts
from sincpro_framework.context.domain import exceptions
from sincpro_framework.context.domain.store import ContextStore, StoreSection, StoreSections
from sincpro_framework.context.entrypoint.facade import use_context
from sincpro_framework.data_layer.store import KeyValueStore, NoticeChannel
from sincpro_framework.sincpro_logger import logger

_said: set[type] = set()


def stores_by_section(sections: StoreSections) -> dict[StoreSection, ContextStore]:
    """The sections a project named, each on its `ContextStore` — a `KeyValueStore` given is
    stood on by a `KeyValueContexts`; a name that is no section is refused by name.

        stores_by_section({"cache": MemcachedKeyValue(mc)})
            ->  {StoreSection.CACHE: KeyValueContexts(MemcachedKeyValue(mc))}
        stores_by_section({"cahce": …})   ->  ValueError: 'cahce' is not a valid StoreSection
        stores_by_section({"notices": RedisNoticeChannel(…)})
            ->  ProgrammingError: the channel is notice_channel=
    """
    named = cast(Mapping[str, Any], sections)
    for name, one in named.items():
        if isinstance(one, NoticeChannel):
            raise exceptions.ProgrammingError(
                f"{name}= takes where a section is saved, not a {type(one).__name__}: the "
                "channel that wakes the waiting is notice_channel="
            )
    return {
        StoreSection(name): one if isinstance(one, ContextStore) else KeyValueContexts(one)
        for name, one in named.items()
    }


def store_context_in(
    store: KeyValueStore | ContextStore,
    notice_channel: NoticeChannel | None = None,
    **sections: Unpack[StoreSections],
) -> ContextStore:
    """Save what the context saves, for the whole process, on `store` — a `KeyValueStore`
    (Redis, Valkey, Memcached, DynamoDB) or a `ContextStore` built with a codec of its own.
    Answers the store set.

        store_context_in(RedisKeyValue(redis))   ->  KeyValueContexts(RedisKeyValue(redis))
        store_context_in(
            RedisKeyValue(redis),
            notice_channel=RedisNoticeChannel(redis),
            cache=MemcachedKeyValue(memcached),                 the cache apart
            interactions=DatabaseKeyValue(                       a table of the project's
                database, template_table.key_value_table("interactions", metadata)
            ),
        )

    What lives there: the process level (`process:<service>`, read by this service's replicas)
    and the global (`global`, every service that set the store) — shared from the next
    generation a bus builds, its first execution, once the service is known — and what every
    bounded context with no store of its own saves: caches, idempotency, drafts, pipeline runs,
    leases, circuits. A bounded context that set its own (`billing.store_context_in(...)`) saves
    everything of its own there instead; its executions are shared only through that one.

    `sections` puts a section on a store of its own (`StoreSection`: `cache`, `idempotency`,
    `drafts`, `sessions`, `interactions`, `pipelines`, `notices`, `leases`, `circuits`,
    `rate_limits`, `auth`, `objects`) — a `KeyValueStore`, or a `ContextStore` with its own
    `entry_ttl`. A section not named stays on `store`.

    `notice_channel` is what wakes the waiting when a change notice is told —
    `RedisNoticeChannel`, `PostgresNoticeChannel` —, what makes a write on one replica heard at
    once by a screen on another. Without one, this process's memory: other replicas read the
    positions every second.
    """
    contexts = store if isinstance(store, ContextStore) else KeyValueContexts(store)
    use_context().root.set(ContextStore, contexts)
    use_context().root.set(StoreSection, stores_by_section(sections))
    if notice_channel is not None:
        use_context().root.set(NoticeChannel, notice_channel)
    return contexts


def process_store(section: StoreSection | None = None) -> ContextStore:
    """The process's store for `section` — the one named for it, else the process's —, else
    this process's memory."""
    root = use_context().root
    named = (root.get(StoreSection) or {}).get(section)
    if isinstance(named, ContextStore):
        return named
    found = root.get(ContextStore)
    return found if isinstance(found, ContextStore) else in_memory_contexts()


def current_store(section: StoreSection | None = None) -> ContextStore:
    """The store of the running context for `section` — the bus in play, else the process —
    else memory."""
    found = use_context().store(section=section)
    return found if found is not None else in_memory_contexts()


def key_value_store_of(store: ContextStore) -> KeyValueStore:
    """The `KeyValueStore` `store` stands on. A store of a project's own that has none is
    answered by this process's memory, said once — what is saved there is never a failed call.

        key_value_store_of(KeyValueContexts(RedisKeyValue(redis)))   ->  that RedisKeyValue
        key_value_store_of(InMemoryContexts())                       ->  its InMemoryKeyValue
        key_value_store_of(ProjectContexts())    # raises ProgrammingError for it
            ->  the process memory's InMemoryKeyValue, and one warning for ProjectContexts

    The warning is said once per store class, not per call."""
    try:
        return store.key_value_store()
    except exceptions.ProgrammingError:
        if type(store) not in _said:
            _said.add(type(store))
            logger.warning(
                f"{type(store).__name__} stands on no KeyValueStore: what the context saves "
                "beside it — leases, circuits, caches, idempotency — is saved in this process's "
                "memory; implement key_value_store() to share it"
            )
        return in_memory_contexts().key_value_store()
