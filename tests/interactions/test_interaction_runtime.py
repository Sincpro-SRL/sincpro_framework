"""What makes an interaction a runtime and not only a shared state: one write at a time, a name that
opens again after it expired, a retried call that runs once, a write from a subscriber that is
not the owner, timers the sweep fires, and an answer that says what a client may call next."""

import threading
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import Field

from sincpro_framework import BoundedContext, DataTransferObject
from sincpro_framework.context import Owner
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.exceptions import ClientError
from sincpro_framework.interactions import (
    Concurrency,
    Interaction,
    InteractionBusy,
    InteractionCommand,
    InteractionNotFound,
    OnExpired,
    Turns,
)

ANA = {"user_id": "ana", "tenant_id": "acme"}


class Checkout(DataTransferObject):
    status: str = "new"
    items: list[str] = Field(default_factory=list)
    paid_with: str = ""
    reminded: int = 0
    released: bool = False


class AddItem(InteractionCommand):
    item: str


class ConfirmPayment(InteractionCommand):
    reference: str


class Remind(InteractionCommand):
    pass


class Leave(InteractionCommand):
    pass


def _bus(name: str) -> BoundedContext:
    bus = BoundedContext(name, log_after_execution=False)
    bus.store_context_in(InMemoryContexts())
    return bus


def _call(bus: BoundedContext, dto: DataTransferObject, who: dict[str, str] = ANA) -> Any:
    with bus.context(who):
        return bus(dto)


def test_the_answer_says_what_a_client_may_call_next_and_when_the_interaction_expires():
    bus = _bus("shop-allowed")

    @bus.interaction
    class Basket(Interaction[Checkout]):
        concurrency = Concurrency.LATEST
        expires = timedelta(hours=1)
        transitions = {"new": {"add"}, "filled": {"pay"}}

        @bus.interaction.operation
        def add(self, dto: AddItem) -> None:
            self.state.items.append(dto.item)
            self.state.status = "filled"

        @bus.interaction.operation
        def pay(self, dto: ConfirmPayment) -> None:
            self.state.status = "paid"

        @bus.interaction.operation
        def release(self, dto: Leave) -> None:
            self.state.released = True

    opened = _call(bus, Basket.Start())
    assert opened.allowed == ["add", "release"]
    assert opened.expires_at is not None and opened.released is False
    filled = _call(bus, AddItem(id=opened.id, item="a1"))
    assert filled.allowed == ["pay", "release"]
    left = _call(bus, Leave(id=opened.id))
    assert (left.released, left.allowed) == (True, [])


def test_a_heartbeat_answers_who_is_here():
    bus = _bus("shop-heartbeat")

    @bus.interaction
    class Basket(Interaction[Checkout]):
        owned_by = Owner.BY_TENANT

    opened = _call(bus, Basket.Start())
    _call(bus, Basket.Heartbeat(id=opened.id, client_id="desk", activity="paying"))
    beat = _call(
        bus,
        Basket.Heartbeat(id=opened.id, client_id="phone", activity="picking"),
        {"tenant_id": "acme", "user_id": "luis"},
    )
    assert [(one.client_id, one.user, one.activity) for one in beat.result] == [
        ("desk", "ana", "paying"),
        ("phone", "luis", "picking"),
    ]


def test_a_named_interaction_that_expired_is_released_and_opened_again():
    bus = _bus("shop-restart")
    released: list[str] = []

    @bus.interaction
    class Basket(Interaction[Checkout]):
        expires = timedelta(seconds=-1)

        @bus.interaction.operation
        def add(self, dto: AddItem) -> None:
            self.state.items.append(dto.item)

        @bus.interaction.operation
        def release(self, dto: Leave) -> None:
            released.append(self.state.status)

    first = _call(bus, Basket.Start(id="dues-2026-12"))
    again = _call(bus, Basket.Start(id="dues-2026-12"))

    assert again.id == first.id == "dues-2026-12"
    assert again.version != first.version and again.state.items == []
    assert released == ["new"]


def test_a_named_interaction_that_expired_is_refused_when_the_class_says_so():
    bus = _bus("shop-refuse")

    @bus.interaction
    class Basket(Interaction[Checkout]):
        expires = timedelta(seconds=-1)
        on_expired = OnExpired.REFUSE

    _call(bus, Basket.Start(id="dues-2026-12"))
    with pytest.raises(ClientError, match="expired"):
        _call(bus, Basket.Start(id="dues-2026-12"))


def test_writes_of_one_interaction_take_turns_and_none_of_them_is_lost():
    bus = _bus("shop-turns")

    @bus.interaction
    class Basket(Interaction[Checkout]):
        concurrency = Concurrency.LATEST

        @bus.interaction.operation
        def add(self, dto: AddItem) -> None:
            items = list(self.state.items)
            threading.Event().wait(0.01)  # a slow write: the next one must wait for it
            self.state.items = [*items, dto.item]

    opened = _call(bus, Basket.Start())
    errors: list[Exception] = []

    def adding(item: str) -> None:
        try:
            _call(bus, AddItem(id=opened.id, item=item))
        except Exception as error:  # noqa: BLE001 - the test reports any
            errors.append(error)

    threads = [threading.Thread(target=adding, args=(f"s{n}",)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    final = _call(bus, Basket.Read(id=opened.id))
    assert sorted(final.state.items) == sorted(f"s{n}" for n in range(8))


def test_a_write_that_waits_past_its_turn_timeout_is_busy():
    bus = _bus("shop-busy")
    started, finish = threading.Event(), threading.Event()

    @bus.interaction
    class Basket(Interaction[Checkout]):
        concurrency = Concurrency.LATEST
        turn_timeout = timedelta(milliseconds=50)

        @bus.interaction.operation
        def add(self, dto: AddItem) -> None:
            started.set()
            finish.wait(2)
            self.state.items.append(dto.item)

    opened = _call(bus, Basket.Start())
    slow = threading.Thread(target=_call, args=(bus, AddItem(id=opened.id, item="a")))
    slow.start()
    started.wait(2)
    try:
        with pytest.raises(InteractionBusy):
            _call(bus, AddItem(id=opened.id, item="b"))
    finally:
        finish.set()
        slow.join()


def test_writes_take_no_turn_when_the_class_runs_them_concurrently():
    bus = _bus("shop-concurrent")

    @bus.interaction
    class Basket(Interaction[Checkout]):
        concurrency = Concurrency.LATEST
        turns = Turns.CONCURRENT

        @bus.interaction.operation
        def add(self, dto: AddItem) -> None:
            self.state.items.append(dto.item)

    opened = _call(bus, Basket.Start())
    assert _call(bus, AddItem(id=opened.id, item="a")).state.items == ["a"]


def test_a_call_retried_with_its_call_id_runs_once():
    bus = _bus("shop-idempotent")
    ran: list[str] = []

    @bus.interaction
    class Basket(Interaction[Checkout]):
        concurrency = Concurrency.LATEST

        @bus.interaction.operation
        def add(self, dto: AddItem) -> int:
            ran.append(dto.item)
            self.state.items.append(dto.item)
            return len(self.state.items)

    opened = _call(bus, Basket.Start())
    first = _call(bus, AddItem(id=opened.id, item="a", call_id="click-1"))
    retry = _call(bus, AddItem(id=opened.id, item="a", call_id="click-1"))

    assert ran == ["a"]
    assert (first.result, retry.result) == (1, 1)
    assert retry.version == first.version and retry.state.items == ["a"]


def test_a_signal_writes_as_the_owner_from_a_call_with_no_owner_in_play():
    bus = _bus("shop-signal")

    @bus.interaction
    class Basket(Interaction[Checkout]):
        @bus.interaction.operation
        def pay(self, dto: ConfirmPayment) -> None:
            self.state.status, self.state.paid_with = "paid", dto.reference

    opened = _call(bus, Basket.Start())

    signaled: Any = Basket.signal(bus, ConfirmPayment(id=opened.id, reference="QR-7"))

    assert (signaled.state.status, signaled.state.paid_with) == ("paid", "QR-7")
    assert _call(bus, Basket.Read(id=opened.id)).state.status == "paid"
    with pytest.raises(InteractionNotFound):
        Basket.signal(bus, ConfirmPayment(id="never", reference="x"))


def test_a_timer_runs_once_when_the_sweep_finds_it_due():
    bus = _bus("shop-timers")

    @bus.interaction
    class Basket(Interaction[Checkout]):
        @bus.interaction.operation
        def add(self, dto: AddItem) -> None:
            self.state.items.append(dto.item)
            self.schedule(timedelta(minutes=10), Remind())

        @bus.interaction.operation
        def remind(self, dto: Remind) -> None:
            self.state.reminded += 1

    opened = _call(bus, Basket.Start())
    _call(bus, AddItem(id=opened.id, version=opened.version, item="a"))

    assert Basket.sweep(bus) == []
    assert _call(bus, Basket.Read(id=opened.id)).state.reminded == 0
    later = datetime.now(UTC) + timedelta(minutes=11)
    Basket.sweep(bus, now=later)
    Basket.sweep(bus, now=later)

    assert _call(bus, Basket.Read(id=opened.id)).state.reminded == 1


def test_an_interaction_schedules_only_its_own_writes():
    bus = _bus("shop-timer-refused")

    class Elsewhere(InteractionCommand):
        pass

    @bus.interaction
    class Basket(Interaction[Checkout]):
        concurrency = Concurrency.LATEST

        @bus.interaction.operation
        def add(self, dto: AddItem) -> None:
            self.schedule(timedelta(minutes=1), Elsewhere())

    opened = _call(bus, Basket.Start())
    with pytest.raises(Exception, match="schedules its own writes"):
        _call(bus, AddItem(id=opened.id, item="a"))


class Form(DataTransferObject):
    name: str = ""
    email: str = ""


class SetName(InteractionCommand):
    name: str


class SetEmail(InteractionCommand):
    email: str


def test_every_stored_write_is_told_to_on_event_once_the_call_answered():
    bus = _bus("shop-events")
    told: list[Any] = []

    @bus.interaction
    class Basket(Interaction[Checkout]):
        concurrency = Concurrency.LATEST

        @bus.interaction.operation
        def add(self, dto: AddItem) -> None:
            self.state.items.append(dto.item)

        @bus.interaction.operation
        def pay(self, dto: ConfirmPayment) -> None:
            self.state.paid_with = dto.reference

        @bus.interaction.operation
        def release(self, dto: Leave) -> None:
            self.state.released = True

        def on_event(self, event) -> None:
            told.append(
                (event.change, event.version, event.member, event.fields, event.actor)
            )

    opened = _call(bus, Basket.Start())
    _call(bus, AddItem(id=opened.id, item="a1"))
    Basket.signal(bus, ConfirmPayment(id=opened.id, reference="qr-1"))
    _call(bus, Leave(id=opened.id))

    assert [(one[0], one[2], one[3]) for one in told] == [
        ("started", "start", ["items", "paid_with", "released", "reminded", "status"]),
        ("changed", "add", ["items"]),
        ("signaled", "pay", ["paid_with"]),
        ("released", "release", ["released"]),
    ]
    versions = [one[1] for one in told]
    assert versions == sorted(set(versions)) and told[1][4] == "ana"


def test_an_event_handler_that_fails_never_undoes_the_write():
    bus = _bus("shop-events-fail")

    @bus.interaction
    class Basket(Interaction[Checkout]):
        concurrency = Concurrency.LATEST

        @bus.interaction.operation
        def add(self, dto: AddItem) -> None:
            self.state.items.append(dto.item)

        def on_event(self, event) -> None:
            raise RuntimeError("broker down")

    opened = _call(bus, Basket.Start())
    added = _call(bus, AddItem(id=opened.id, item="a1"))

    assert added.state.items == ["a1"]


def _bus_without_history() -> type:
    class Plain(Interaction[Checkout]):
        pass

    return Plain


def test_a_class_that_keeps_history_answers_who_wrote_what_and_when():
    bus = _bus("shop-history")

    @bus.interaction
    class Basket(Interaction[Checkout]):
        concurrency = Concurrency.LATEST
        history = 2

        @bus.interaction.operation
        def add(self, dto: AddItem) -> None:
            self.state.items.append(dto.item)

    opened = _call(bus, Basket.Start())
    first = _call(bus, AddItem(id=opened.id, item="a1"))
    second = _call(bus, AddItem(id=opened.id, item="b2"))
    written = _call(bus, Basket.History(id=opened.id)).result

    assert [(one.version, one.member, one.change, one.actor) for one in written] == [
        (first.version, "add", "changed", "ana"),
        (second.version, "add", "changed", "ana"),
    ]
    assert not hasattr(_bus_without_history(), "History")


def test_merge_applies_a_write_over_an_older_version_when_its_fields_were_not_touched():
    bus = _bus("shop-merge")

    @bus.interaction
    class Profile(Interaction[Form]):
        concurrency = Concurrency.MERGE
        owned_by = Owner.BY_TENANT

        @bus.interaction.operation
        def set_name(self, dto: SetName) -> None:
            self.state.name = dto.name

        @bus.interaction.operation
        def set_email(self, dto: SetEmail) -> None:
            self.state.email = dto.email

    opened = _call(bus, Profile.Start())
    read = opened.version
    named = _call(bus, SetName(id=opened.id, version=read, name="Ana"))
    merged = _call(bus, SetEmail(id=opened.id, version=read, email="a@x.bo"))

    assert (merged.state.name, merged.state.email) == ("Ana", "a@x.bo")
    assert merged.version > named.version
    with pytest.raises(ClientError):
        _call(bus, SetName(id=opened.id, version=read, name="Luis"))


def test_the_sweep_cron_runs_every_interaction_a_bus_registered_and_problems_are_named():
    from sincpro_framework.entrypoints.adapters.cron import interaction_sweeps
    from sincpro_framework.entrypoints.adapters.cron.adapters.in_memory_runs import (
        InMemoryRuns,
    )
    from sincpro_framework.entrypoints.adapters.cron.domain.cron import Tick
    from sincpro_framework.interactions import find_interaction_problems

    bus = _bus("shop-crons")
    released: list[str] = []

    @bus.interaction
    class Basket(Interaction[Checkout]):
        expires = timedelta(seconds=-1)

        @bus.interaction.operation
        def release(self, dto: Leave) -> None:
            released.append(self.state.status)

    @bus.interaction
    class Room(Interaction[Checkout]):
        expires = timedelta(hours=1)

    _call(bus, Basket.Start())
    crons = interaction_sweeps(bus)
    definitions = crons._definitions  # the registry as the gateway reads it
    assert sorted(definitions) == ["shop-crons.Basket.sweep", "shop-crons.Room.sweep"]
    definition = definitions["shop-crons.Basket.sweep"]
    definition.cron_class().run(Tick("x", datetime.now(UTC), InMemoryRuns()))

    assert released == ["new"]
    assert (
        find_interaction_problems(bus) == []
    )  # expiring with no release is a choice: nothing held


def test_two_replicas_on_one_store_take_turns_and_a_signal_on_one_is_read_on_the_other():
    store = InMemoryContexts()
    replicas = []
    for _ in range(2):
        bus = BoundedContext("shop-replicas", log_after_execution=False)
        bus.store_context_in(store)
        replicas.append(bus)

    def declare(bus: BoundedContext) -> type:
        @bus.interaction
        class Purchase(Interaction[Checkout]):
            concurrency = Concurrency.LATEST
            history = 20

            @bus.interaction.operation
            def add(self, dto: AddItem) -> None:
                self.state.items.append(dto.item)

            @bus.interaction.operation
            def pay(self, dto: ConfirmPayment) -> None:
                self.state.paid_with = dto.reference
                self.state.status = "paid"

        return Purchase

    first, second = (declare(bus) for bus in replicas)
    opened = _call(replicas[0], first.Start())
    workers = [
        threading.Thread(
            target=_call, args=(replicas[n % 2], AddItem(id=opened.id, item=f"s{n}"))
        )
        for n in range(10)
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    second.signal(
        replicas[1], ConfirmPayment(id=opened.id, reference="qr-9", call_id="evt-1")
    )
    second.signal(
        replicas[1], ConfirmPayment(id=opened.id, reference="qr-9", call_id="evt-1")
    )
    seen = _call(replicas[0], first.Read(id=opened.id))

    assert sorted(seen.state.items) == sorted(f"s{n}" for n in range(10))
    assert (seen.state.status, seen.state.paid_with) == ("paid", "qr-9")
    assert len(_call(replicas[0], first.History(id=opened.id)).result) == 12
