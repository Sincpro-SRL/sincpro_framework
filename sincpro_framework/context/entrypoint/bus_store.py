"""`BusStoreMixin`: what a `BoundedContext` adds to say where its bounded context saves what it
saves — `billing.store()`, `billing.store(StoreSection.CACHE)`.

    billing.store_context_in(KeyValueContexts(RedisKeyValue(redis)))   its own store
    billing.store()      ->  that store, else the process's (`store_context_in(...)`), else memory
    billing.store(StoreSection.CACHE)   ->  the store named for its cache, else the same chain

Context: every component that saves something for a bus — its cache and idempotency
(`billing.cache`, `billing.idempotency`), its drafts, its pipeline runs, its leases, its interactions —
asks `billing.store(section)` at every call, so a store set after a component was wired is the one
it saves on.
"""

from typing import TYPE_CHECKING, Any

from sincpro_framework.context.domain.node import Values
from sincpro_framework.context.domain.store import ContextStore, StoreSection
from sincpro_framework.context.entrypoint.facade import use_context
from sincpro_framework.context.entrypoint.resolution import process_store
from sincpro_framework.data_layer.store import ChangeNotices, NoticeChannel
from sincpro_framework.data_layer.store.adapters.notice_channels import process_channel


class BusStoreMixin:
    """Where the bounded context saves what it saves: its own store, else the process's."""

    _published: Values

    if TYPE_CHECKING:

        @property
        def name(self) -> str:
            """The bus's name — declared for the type checker; `BoundedContext` defines it."""
            ...

    def store(self, section: StoreSection | None = None) -> ContextStore:
        """Where this bounded context saves `section`: the store it named for the section, else
        its own store, else the process's for the section, else the process's, else this
        process's memory.

            billing.store()                     ->  billing's Redis
            billing.store(StoreSection.CACHE)   ->  the Memcached billing named for its cache
        """
        own = self._published.current
        named = (own.get(StoreSection) or {}).get(section)
        if isinstance(named, ContextStore):
            return named
        found: Any = own.get(ContextStore)
        return found if isinstance(found, ContextStore) else process_store(section)


def notices_of(bounded_context: Any) -> ChangeNotices:
    """Where `bounded_context`'s change notices are saved and what wakes whoever waits on them — its
    notices' store and channel, else the process's, else this process's memory: what a stream
    of changes reads outside any execution of the bus.

        notices_of(billing)   ->  ChangeNotices(billing's notices store, RedisNoticeChannel(…))
    """
    own: Any = bounded_context._published.current.get(NoticeChannel)
    process: Any = use_context().root.get(NoticeChannel)
    saved_on = bounded_context.store(StoreSection.NOTICES).key_value_store()
    channel = (
        own
        if isinstance(own, NoticeChannel)
        else process if isinstance(process, NoticeChannel) else process_channel(saved_on)
    )
    return ChangeNotices(saved_on, channel)
