"""`BusStoreMixin`: what a `UseFramework` adds to say where its bounded context saves what it
saves — `billing.store()`.

    billing.store_context_in(KeyValueContexts(RedisKeyValue(redis)))   its own store
    billing.store()      ->  that store, else the process's (`store_context_in(...)`), else memory

Context: every component that saves something for a bus — its cache and idempotency
(`bus.cache`, `bus.idempotency`), its drafts, its pipeline runs, its leases — asks `bus.store()`
at every call, so a store set after a component was wired is the one it saves on.
"""

from typing import TYPE_CHECKING, Any

from sincpro_framework.context.domain.node import Values
from sincpro_framework.context.domain.store import ContextStore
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
            """The bus's name — declared for the type checker; `UseFramework` defines it."""
            ...

    def store(self) -> ContextStore:
        """Where this bounded context saves what it saves: its own store, else the process's,
        else this process's memory."""
        own: Any = self._published.current.get(ContextStore)
        return own if isinstance(own, ContextStore) else process_store()


def notices_of(bus: Any) -> ChangeNotices:
    """Where `bus`'s change notices are saved and what wakes whoever waits on them — its store
    and channel, else the process's, else this process's memory: what a stream of changes reads
    outside any execution of the bus.

        notices_of(billing)   ->  ChangeNotices(billing's store, RedisNoticeChannel(…))
    """
    own: Any = bus._published.current.get(NoticeChannel)
    process: Any = use_context().root.get(NoticeChannel)
    saved_on = bus.store().key_value_store()
    channel = (
        own
        if isinstance(own, NoticeChannel)
        else process if isinstance(process, NoticeChannel) else process_channel(saved_on)
    )
    return ChangeNotices(saved_on, channel)
