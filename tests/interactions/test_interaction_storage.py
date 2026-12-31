"""How interactions are stored so they hold at any size: every owner of a named id kept, so a
signal runs as its own owner; owners that leave the index with their last interaction; an index
of what is open, with no count too large to list; a sweep that reads only what is due; and the
problems of a store that would lose them.
"""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from sincpro_framework import BoundedContext, DataTransferObject
from sincpro_framework.context import ContextStore, Entry, Owner
from sincpro_framework.context.adapters.stores import InMemoryContexts, KeyValueContexts
from sincpro_framework.data_layer.store import KeyValueStore, Leases
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.interactions import (
    Interaction,
    InteractionCommand,
    find_interaction_problems,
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


def _call(bus: BoundedContext, dto: DataTransferObject, who: dict[str, str] = ANA) -> Any:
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
    bus = BoundedContext("dues-owners", log_after_execution=False)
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
    bus = BoundedContext("dues-one-owner", log_after_execution=False)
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
    bus = BoundedContext("dues-pruned", log_after_execution=False)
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
    bus = BoundedContext("dues-many", log_after_execution=False)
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


class SharedStore(InMemoryKeyValue):
    """A store every replica shares, counting the reads asked of it: each one crosses the
    network."""

    def __init__(self) -> None:
        super().__init__()
        self.reads = 0

    def get_many(self, keys: list[str]) -> list[bytes | None]:
        self.reads += 1
        return super().get_many(keys)


def test_a_listing_asks_the_store_as_often_with_forty_open_as_with_one():
    store = SharedStore()
    bus = BoundedContext("dues-listed-together", log_after_execution=False)
    bus.store_context_in(KeyValueContexts(store))

    @bus.interaction
    class Seat(Interaction[Dues]):
        owned_by = ()

    asked: list[int] = []
    for opened, expected in ((1, 1), (39, 40)):
        for _ in range(opened):
            _call(bus, Seat.Start())
        store.reads = 0
        assert len(_call(bus, Seat.List()).items) == expected
        asked.append(store.reads)

    assert asked[0] == asked[1]


def test_a_sweep_reads_only_the_interactions_that_are_due():
    store = CountingContexts()
    bus = BoundedContext("dues-due", log_after_execution=False)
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


def test_find_problems_names_a_deadline_the_store_outlives_and_not_living_in_memory():
    """Living in process memory is a choice: only the deadline the store forgets is named."""
    forgetful = BoundedContext("dues-problems", log_after_execution=False)

    @forgetful.interaction
    class Claim(Interaction[Dues]):
        expires = timedelta(days=30)

        @forgetful.interaction.operation
        def release(self, dto: Close) -> None:
            """Gives back what it holds."""

    assert find_interaction_problems(forgetful) == [
        "dues-problems.Claim expires after 30 days, 0:00:00 but its store forgets an entry 7 "
        "days, 0:00:00 after its last write: it is gone before its deadline and its release "
        "never runs — give the interactions a store with a longer entry_ttl "
        "(store_context_in(store, interactions=KeyValueContexts(…, entry_ttl=…)))",
    ]

    forgetful.store_context_in(
        InMemoryKeyValue(), interactions=InMemoryContexts(entry_ttl=timedelta(days=90))
    )
    assert find_interaction_problems(forgetful) == []


def test_an_owner_s_index_is_spread_so_one_save_rewrites_a_part_of_it():
    """A thousand open interactions of one owner: no document of its index holds more than a
    share of them, so saving one rewrites that share, never the whole index."""
    store = InMemoryKeyValue()
    bus = BoundedContext("dues-spread", log_after_execution=False)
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


def test_a_save_that_loses_never_leaves_what_is_due_unswept():
    """The second write read an older version and drops the timer: it loses (`EntryConflict`)
    and the index still says the timer is due — the sweep fires it."""
    from sincpro_framework.context import EntryConflict
    from sincpro_framework.interactions.adapters.entries import StoredInteraction

    bus = BoundedContext("dues-lost-save", log_after_execution=False)
    bus.store_context_in(KeyValueContexts(InMemoryKeyValue()))

    @bus.interaction
    class Reminder(Interaction[Dues]):
        owned_by = ()

    opened = _call(bus, Reminder.Start())
    entries = Reminder._entries(bus)
    stored = entries.read(opened.id)
    assert stored is not None
    soon = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    with_timer = StoredInteraction(
        **{
            **stored.__dict__,
            "timers": [{"at": soon, "member": "pay", "values": {}, "call_id": "t1"}],
        }
    )
    entries.save(opened.id, with_timer, stored.version)

    with pytest.raises(EntryConflict):
        entries.save(
            opened.id, StoredInteraction(**{**stored.__dict__, "timers": []}), stored.version
        )

    later = datetime.now(UTC) + timedelta(hours=1)
    assert [interaction_id for interaction_id, _ in entries.due_by(later)] == [opened.id]


def test_an_owner_that_opened_another_meanwhile_stays_in_the_owners_index(monkeypatch):
    """One interaction of the owner is forgotten while another is opened: the forgetting saw an
    empty index, the opening registered the owner — the owner is put back, never left out."""
    bus = BoundedContext("dues-owner-race", log_after_execution=False)
    bus.store_context_in(InMemoryContexts())

    @bus.interaction
    class Basket(Interaction[Dues]):
        owned_by = ()

    first = _call(bus, Basket.Start())
    entries = Basket._entries(bus)
    _call(bus, Basket.Start())  # the other one, opened while the first is forgotten
    real = entries._index
    asked: list[int] = []

    def stale_first() -> dict:
        asked.append(1)
        return {} if len(asked) == 1 else real()  # the first look saw nothing open

    monkeypatch.setattr(entries, "_index", stale_first)

    entries._forgotten(first.id)

    assert len(asked) == 2  # it looked again after taking the owner out
    assert len(entries.owners()) == 1


def test_a_listing_never_forgets_a_start_on_its_way():
    """A start indexed its interaction and has not stored it yet: a listing that reads the index
    in between leaves it alone; one indexed long ago and never stored is forgotten."""
    store = InMemoryKeyValue()
    bus = BoundedContext("dues-pending", log_after_execution=False)
    bus.store_context_in(KeyValueContexts(store))

    @bus.interaction
    class Seat(Interaction[Dues]):
        owned_by = ()

    entries = Seat._entries(bus)
    entries._opened("on-its-way", None)

    assert entries.stored() == []
    assert "on-its-way" in entries._index()

    shard = entries._index_shard("on-its-way")
    held = json.loads(store.get(shard) or b"{}")
    held["on-its-way"]["at"] = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
    store.set(shard, json.dumps(held).encode())

    assert entries.stored() == []
    assert "on-its-way" not in entries._index()
