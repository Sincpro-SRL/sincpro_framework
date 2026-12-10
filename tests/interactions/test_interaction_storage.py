"""How interactions are stored so they hold at any size: every owner of a named id kept, so a
signal runs as its own owner; owners that leave the index with their last interaction; an index
of what is open, with no count too large to list; a sweep that reads only what is due; and the
problems of a store that would lose them.
"""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from sincpro_framework import DataTransferObject, UseFramework
from sincpro_framework.context import (
    ContextStore,
    Entry,
    InMemoryContexts,
    KeyValueContexts,
    Owner,
)
from sincpro_framework.data_layer.store import InMemoryKeyValue, KeyValueStore, Leases
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.interactions import (
    Interaction,
    InteractionCommand,
    find_problems,
)

ANA = {"user_id": "ana", "tenant_id": "acme"}
LUIS = {"user_id": "luis", "tenant_id": "globex"}


class Dues(DataTransferObject):
    status: str = "open"
    paid_by: str = ""


class Pay(InteractionCommand):
    reference: str = ""


class Close(InteractionCommand):
    pass


def _call(bus: UseFramework, dto: DataTransferObject, who: dict[str, str] = ANA) -> Any:
    with bus.context(who):
        return bus(dto)


class CountingContexts(ContextStore):
    """A store that counts the entries read — what a sweep costs."""

    def __init__(self) -> None:
        self.inner = InMemoryContexts()
        self.reads = 0

    def save(self, key: str, values: Any, ttl: timedelta | None = None) -> None:
        self.inner.save(key, values, ttl)

    def load(self, key: str) -> dict[str, Any] | None:
        return self.inner.load(key)

    def delete(self, key: str) -> None:
        self.inner.delete(key)

    def version(self, key: str) -> int:
        return self.inner.version(key)

    def save_entry(self, key: str, values: Any, expected: int) -> Entry:
        return self.inner.save_entry(key, values, expected)

    def get_entry(self, key: str) -> Entry | None:
        self.reads += 1
        return self.inner.get_entry(key)

    def delete_entry(self, key: str) -> None:
        self.inner.delete_entry(key)

    def list_entries(self, folder: str) -> list[str]:
        return self.inner.list_entries(folder)

    def leases(self) -> Leases:
        return self.inner.leases()

    def key_value_store(self) -> KeyValueStore:
        return self.inner.key_value_store()


def test_a_named_id_two_tenants_open_signals_the_owner_the_context_names():
    """acme and globex both open `dues-2026-12`: a signal inside acme's context pays acme's;
    outside any owner it is refused, never run as whichever opened it last."""
    bus = UseFramework("dues-owners", log_after_execution=False)
    bus.store_context_in(InMemoryContexts())

    @bus.interaction
    class MonthlyDues(Interaction[Dues]):
        owned_by = Owner.BY_TENANT

        @bus.interaction.operation
        def pay(self, dto: Pay) -> None:
            self.state.status, self.state.paid_by = "paid", dto.reference

    _call(bus, MonthlyDues.Start(id="dues-2026-12"), ANA)
    _call(bus, MonthlyDues.Start(id="dues-2026-12"), LUIS)

    with bus.context({"tenant_id": "acme"}):
        MonthlyDues.signal(bus, Pay(id="dues-2026-12", reference="qr-1"))
    with pytest.raises(ProgrammingError, match="open for 2 owners"):
        MonthlyDues.signal(bus, Pay(id="dues-2026-12", reference="qr-2"))

    acme = _call(bus, MonthlyDues.Read(id="dues-2026-12"), ANA)
    globex = _call(bus, MonthlyDues.Read(id="dues-2026-12"), LUIS)
    assert (acme.state.status, acme.state.paid_by) == ("paid", "qr-1")
    assert globex.state.status == "open"


def test_one_owner_of_an_id_is_signalled_from_anywhere():
    bus = UseFramework("dues-one-owner", log_after_execution=False)
    bus.store_context_in(InMemoryContexts())

    @bus.interaction
    class Checkout(Interaction[Dues]):
        @bus.interaction.operation
        def pay(self, dto: Pay) -> None:
            self.state.status = "paid"

    opened = _call(bus, Checkout.Start())
    Checkout.signal(bus, Pay(id=opened.id, reference="qr-9"))

    assert _call(bus, Checkout.Read(id=opened.id)).state.status == "paid"


def test_an_owner_leaves_the_owners_index_with_its_last_interaction():
    bus = UseFramework("dues-pruned", log_after_execution=False)
    bus.store_context_in(InMemoryContexts())

    @bus.interaction
    class Basket(Interaction[Dues]):
        expires = timedelta(seconds=-1)

        @bus.interaction.operation
        def release(self, dto: Close) -> None:
            self.state.status = "closed"

    _call(bus, Basket.Start(), ANA)
    _call(bus, Basket.Start(), LUIS)
    assert len(Basket._entries(bus).owners()) == 2

    Basket.sweep(bus)
    Basket.sweep(bus)

    assert Basket._entries(bus).owners() == []


def test_more_open_interactions_than_any_listing_cap_are_listed_and_swept():
    """1,050 open interactions of one owner on a shared store: every one listed, and every one
    released by one sweep once due — no folder listing that stops at a thousand."""
    bus = UseFramework("dues-many", log_after_execution=False)
    bus.store_context_in(KeyValueContexts(InMemoryKeyValue()))
    released: list[str] = []

    @bus.interaction
    class Ticket(Interaction[Dues]):
        owned_by = ()
        expires = timedelta(hours=1)

        @bus.interaction.operation
        def release(self, dto: Close) -> None:
            released.append(str(dto.id))

    for _ in range(1050):
        _call(bus, Ticket.Start())

    assert len(_call(bus, Ticket.List()).items) == 1050
    assert Ticket.sweep(bus) == []

    swept = Ticket.sweep(bus, now=datetime.now(UTC) + timedelta(hours=2))

    assert len(swept) == 1050
    assert sorted(released) == sorted(swept)


def test_a_sweep_reads_only_the_interactions_that_are_due():
    store = CountingContexts()
    bus = UseFramework("dues-due", log_after_execution=False)
    bus.store_context_in(store)

    @bus.interaction
    class Hold(Interaction[Dues]):
        owned_by = ()
        expires = timedelta(hours=1)

        @bus.interaction.operation
        def release(self, dto: Close) -> None:
            self.state.status = "released"

    for _ in range(40):
        _call(bus, Hold.Start())
    store.reads = 0

    assert Hold.sweep(bus) == []
    assert store.reads == 0

    later = datetime.now(UTC) + timedelta(hours=2)
    assert len(Hold.sweep(bus, now=later)) == 40


def test_find_problems_names_interactions_no_store_was_set_for_and_a_deadline_the_store_outlives():
    forgetful = UseFramework("dues-problems", log_after_execution=False)

    @forgetful.interaction
    class Claim(Interaction[Dues]):
        expires = timedelta(days=30)

        @forgetful.interaction.operation
        def release(self, dto: Close) -> None:
            """Gives back what it holds."""

    assert find_problems(forgetful) == [
        "dues-problems's interactions are saved in this process's memory: a restart loses "
        "every open one and another replica never sees it — store_context_in(store), or "
        "store_context_in(store, interactions=…) for a store of their own",
        "dues-problems.Claim expires after 30 days, 0:00:00 but its store forgets an entry 7 "
        "days, 0:00:00 after its last write: it is gone before its deadline and its release "
        "never runs — give the interactions a store with a longer entry_ttl "
        "(store_context_in(store, interactions=KeyValueContexts(…, entry_ttl=…)))",
    ]

    forgetful.store_context_in(
        InMemoryKeyValue(), interactions=InMemoryContexts(entry_ttl=timedelta(days=90))
    )
    assert find_problems(forgetful) == []


def test_an_owner_s_index_is_spread_so_one_save_rewrites_a_part_of_it():
    """A thousand open interactions of one owner: no document of its index holds more than a
    share of them, so saving one rewrites that share, never the whole index."""
    store = InMemoryKeyValue()
    bus = UseFramework("dues-spread", log_after_execution=False)
    bus.store_context_in(KeyValueContexts(store))

    @bus.interaction
    class Note(Interaction[Dues]):
        owned_by = ()

    for _ in range(1000):
        _call(bus, Note.Start())

    shards = [
        json.loads(value)
        for key, (value, _) in store._values.items()
        if "SINCPRO_INTERACTION_INDEX" in key
    ]
    assert sum(len(one) for one in shards) == 1000
    assert len(shards) == 16
    assert max(len(one) for one in shards) < 120
