"""A section on a store of its own: every component asks for its section, the project names the
store of any of them, and every other section stays on the one store.

    store_context_in(RedisKeyValue(redis), cache=MemcachedKeyValue(mc))

The nearest level decides whole: a bounded context's section, else its store, else the
process's section, else the process's store, else this process's memory.
"""

from datetime import timedelta
from typing import Any

import fakeredis
import pytest

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.context import (
    InMemoryContexts,
    KeyValueContexts,
    StoreSection,
    store_context_in,
    use_context,
)
from sincpro_framework.context.entrypoint.resolution import current_store, process_store
from sincpro_framework.data_layer.store import (
    ChangeNotice,
    InMemoryKeyValue,
    InMemoryNoticeChannel,
    RedisKeyValue,
)
from sincpro_framework.interactions import Interaction, InteractionCommand


def _keys(store: InMemoryKeyValue) -> list[str]:
    """What `store` holds, by key — read through its own map, the way a test inspects it."""
    return list(store._values)


def test_one_store_holds_every_section():
    store = InMemoryKeyValue()

    contexts = store_context_in(store)

    for section in StoreSection:
        assert process_store(section) is contexts
    assert process_store() is contexts


def test_a_section_named_apart_is_saved_there_and_the_rest_on_the_one_store():
    one, cache = InMemoryKeyValue(), InMemoryKeyValue()
    contexts = store_context_in(one, cache=cache)

    assert process_store(StoreSection.CACHE).key_value_store() is cache
    assert process_store(StoreSection.DRAFTS) is contexts
    assert current_store(StoreSection.CACHE).key_value_store() is cache
    assert current_store(StoreSection.INTERACTIONS) is contexts


def test_a_section_given_as_a_context_store_keeps_its_own():
    drafts = InMemoryContexts(entry_ttl=timedelta(days=90))

    store_context_in(InMemoryKeyValue(), drafts=drafts)

    assert use_context().store_in_use(section=StoreSection.DRAFTS) is drafts


def test_an_unknown_section_is_refused_by_name():
    with pytest.raises(ValueError, match="cahce"):
        store_context_in(InMemoryKeyValue(), cahce=InMemoryKeyValue())  # type: ignore[call-arg]


def test_a_bounded_context_s_store_wins_over_the_process_s_section():
    """`billing` named a store of its own: its cache is there, not on the process's cache —
    unless it names a cache of its own."""
    store_context_in(InMemoryKeyValue(), cache=InMemoryKeyValue())
    billing = UseFramework("billing", log_after_execution=False)
    own = KeyValueContexts(InMemoryKeyValue())
    billing.store_context_in(own)

    assert billing.store(StoreSection.CACHE) is own

    its_cache = InMemoryKeyValue()
    billing.store_context_in(own, cache=its_cache)

    assert billing.store(StoreSection.CACHE).key_value_store() is its_cache
    assert billing.store(StoreSection.DRAFTS) is own


def test_a_bounded_context_with_no_store_uses_the_process_s_sections():
    cache = InMemoryKeyValue()
    contexts = store_context_in(InMemoryKeyValue(), cache=cache)
    sales = UseFramework("sales", log_after_execution=False)

    assert sales.store(StoreSection.CACHE).key_value_store() is cache
    assert sales.store(StoreSection.DRAFTS) is contexts


def test_inside_an_execution_the_bus_s_section_is_the_context_s():
    sales = UseFramework("sales", log_after_execution=False)
    drafts = InMemoryKeyValue()
    sales.store_context_in(InMemoryKeyValue(), drafts=drafts)

    class CommandWhere(DataTransferObject):
        pass

    class ResponseWhere(DataTransferObject):
        drafts: bool
        cache: bool

    @sales.feature(CommandWhere)
    class Where(Feature):
        def execute(self, dto: CommandWhere) -> ResponseWhere:
            here = use_context()
            return ResponseWhere(
                drafts=here.store_in_use(section=StoreSection.DRAFTS).key_value_store()
                is drafts,
                cache=here.store_in_use(section=StoreSection.CACHE).key_value_store()
                is drafts,
            )

    assert sales(CommandWhere(), ResponseWhere) == ResponseWhere(drafts=True, cache=False)


def test_the_bus_s_cache_writes_on_the_cache_s_store():
    server = fakeredis.FakeServer()
    one = RedisKeyValue(fakeredis.FakeRedis(server=server), prefix="one:")
    cache = RedisKeyValue(fakeredis.FakeRedis(server=server), prefix="cache:")
    sales = UseFramework("sales", log_after_execution=False)
    sales.store_context_in(one, cache=cache)

    @sales.cache.ttl(timedelta(minutes=5))
    def rate(currency: str) -> int:
        return 7

    assert rate("BOB") == 7
    written = [
        str(key)
        for key in fakeredis.FakeRedis(server=server, decode_responses=True).keys("*")
    ]
    assert any(key.startswith("cache:") for key in written)
    assert not any(key.startswith("one:") and "rate" in key for key in written)


def test_notices_are_saved_on_their_section_and_woken_by_the_channel_named():
    one, notices = InMemoryKeyValue(), InMemoryKeyValue()
    channel = InMemoryNoticeChannel()
    sales = UseFramework("sales", log_after_execution=False)
    sales.store_context_in(one, notice_channel=channel, notices=notices)

    with sales.context({}):
        told = use_context().notices()
        told.notify("balance:sales:C-1", "3")

    assert told.channel is channel
    assert told.store is notices
    assert f"{ChangeNotice.NAMESPACE}:balance:sales:C-1" in _keys(notices)
    assert not any(ChangeNotice.NAMESPACE in key for key in _keys(one))


def test_an_interaction_is_saved_on_the_interactions_store():
    one, interactions = InMemoryKeyValue(), InMemoryKeyValue()
    sales = UseFramework("sales", log_after_execution=False)
    sales.store_context_in(one, interactions=interactions)

    class Basket(DataTransferObject):
        items: list[str] = []

    class AddItem(InteractionCommand):
        item: str

    @sales.interaction
    class Shopping(Interaction[Basket]):
        owned_by = ()

        @sales.interaction.operation
        def add(self, dto: AddItem) -> None:
            self.state.items.append(dto.item)

    opened: Any = sales(Shopping.Start())
    sales(AddItem(id=opened.id, version=opened.version, item="tea"))

    assert any("SINCPRO_INTERACTION_CONTEXT" in key for key in _keys(interactions))
    assert not any("SINCPRO_INTERACTION_CONTEXT" in key for key in _keys(one))


def test_a_scope_that_hid_what_it_inherited_saves_in_memory_and_never_fails():
    """`clear()` hides every inherited value of a scope — the stores and their sections too: what
    it saves goes to this process's memory, as before sections existed, never an error."""
    store_context_in(InMemoryKeyValue(), drafts=InMemoryKeyValue())

    with use_context().scoped({"tenant_id": "acme"}) as scope:
        scope.clear()
        drafts = use_context().drafts()

    assert drafts is not None


@pytest.fixture(params=["memory", "redis"])
def any_context_store(request) -> InMemoryContexts | KeyValueContexts:
    if request.param == "memory":
        return InMemoryContexts()
    return KeyValueContexts(RedisKeyValue(fakeredis.FakeRedis()))


def test_what_a_store_holds_reads_the_same_on_any_engine_and_empties_whole(any_context_store):
    """A test filters a store's contents by the keys the components write — a draft by its
    key, a context by its name — whatever engine the store stands on."""
    any_context_store.save("tenant:acme", {"lang": "es"})
    any_context_store.save_entry(
        "SINCPRO_ENTITY_DRAFT_CONTEXT:user=ana:billing.Invoice%3A7", {"total": 8}, 0
    )
    any_context_store.key_value_store().set("cache:rates:USD", b'{"rate": 6.96}')

    assert any_context_store.contents() == {
        "tenant:acme": {"lang": "es"},
        "SINCPRO_ENTITY_DRAFT_CONTEXT:user=ana:billing.Invoice%3A7": {"total": 8},
        "cache:rates:USD": {"rate": 6.96},
    }
    any_context_store.empty()
    assert any_context_store.contents() == {}
