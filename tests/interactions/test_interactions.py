"""A session the client drives: one class, its state in the context store, its methods on the bus.

Whose the entry is comes from the context of the call. The default is one user. `()` is
everybody's. `("api_key",)` is whoever the call names with that key. Two writers of one entry
lose on the version they read. A seat two people want is a Feature, not a shared session.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import Field

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.context import InMemoryContexts
from sincpro_framework.context.domain.exceptions import EntryConflict
from sincpro_framework.ddd.exceptions import DomainError
from sincpro_framework.exceptions import ClientError, ProgrammingError
from sincpro_framework.interactions import (
    Interaction,
    InteractionCommand,
    InteractionNotFound,
)
from sincpro_framework.introspection.metamodel import metamodel_of

ANA = {"user_id": "ana"}
LUIS = {"user_id": "luis"}
HELD: set[str] = set()


def _bus(name: str) -> UseFramework:
    """A bus whose sessions stay in this test, not in the process store."""
    bus = UseFramework(name, log_after_execution=False)
    bus.store_context_in(InMemoryContexts())
    return bus


def _call(bus: UseFramework, who: dict[str, str], dto: DataTransferObject) -> Any:
    """Run `dto` as `who`. The envelope is the generated answer model."""
    with bus.context(who):
        return bus(dto)


class Quote(DataTransferObject):
    """What quoting a seat answers."""

    total: int


class CommandQuote(DataTransferObject):
    """Ask what the seats cost. The session does not price them itself."""

    seats: list[str]


class CommandHoldSeat(DataTransferObject):
    """Hold one seat. The second hold of the same seat is refused."""

    seat: str


class HeldSeat(DataTransferObject):
    """The seat that was held."""

    seat: str


class CommandFreeSeat(DataTransferObject):
    """Give a seat back."""

    seat: str


class PurchaseState(DataTransferObject):
    """What the buyer is looking at, on the server."""

    status: str = "new"
    seats: list[str] = Field(default_factory=list)
    total: int | None = None


class ValidatePurchase(InteractionCommand):
    """Price the seats."""

    seats: list[str]


class HoldPurchase(InteractionCommand):
    """Hold one seat for this session."""

    seat: str


class ReleasePurchase(InteractionCommand):
    """Leave, and give back what the session held."""


def test_one_user_owns_the_session_and_two_devices_lose_a_stale_version():
    """Ana's phone and desktop share one entry. Luis does not see it. The seat is the Feature's."""
    HELD.clear()
    sales = _bus("tickets-user")

    @sales.feature(CommandQuote)
    class QuoteSeats(Feature):
        def execute(self, dto: CommandQuote) -> Quote:
            return Quote(total=len(dto.seats) * 10)

    @sales.feature(CommandHoldSeat)
    class HoldOneSeat(Feature):
        def execute(self, dto: CommandHoldSeat) -> HeldSeat:
            if dto.seat in HELD:
                raise DomainError(f"{dto.seat} is held")
            HELD.add(dto.seat)
            return HeldSeat(seat=dto.seat)

    @sales.interaction
    class BuyTicket(Interaction[PurchaseState]):
        def validate(self, dto: ValidatePurchase) -> Quote:
            quote = self.feature_bus(CommandQuote(seats=dto.seats), Quote)
            self.state.seats = list(dto.seats)
            self.state.total = quote.total
            self.state.status = "quoted"
            return quote

        def hold(self, dto: HoldPurchase) -> HeldSeat:
            held = self.feature_bus(CommandHoldSeat(seat=dto.seat), HeldSeat)
            self.state.seats = [dto.seat]
            self.state.status = "held"
            return held

    opened = _call(sales, ANA, BuyTicket.Start())
    quoted = _call(
        sales, ANA, ValidatePurchase(id=opened.id, version=opened.version, seats=["a"])
    )
    assert quoted.result.total == 10
    assert quoted.state.status == "quoted"
    assert quoted.version != opened.version

    with pytest.raises(ClientError, match="version"):
        _call(sales, ANA, ValidatePurchase(id=opened.id, seats=["b"]))

    seen = _call(sales, ANA, BuyTicket.Read(id=opened.id))
    assert seen.version == quoted.version
    assert seen.state.total == 10

    beat = _call(
        sales, ANA, BuyTicket.Heartbeat(id=opened.id, client_id="phone", says="picking")
    )
    assert beat.version == quoted.version
    present = _call(sales, ANA, BuyTicket.Presence(id=opened.id))
    assert present.version == quoted.version
    assert present.result[0]["client_id"] == "phone"
    assert present.result[0]["user"] == "ana"
    assert present.result[0]["says"] == "picking"

    with pytest.raises(EntryConflict):
        _call(
            sales,
            ANA,
            ValidatePurchase(id=opened.id, version=opened.version, seats=["b"]),
        )
    moved = _call(
        sales, ANA, ValidatePurchase(id=opened.id, version=quoted.version, seats=["b"])
    )
    assert moved.state.seats == ["b"]

    with pytest.raises(InteractionNotFound):
        _call(sales, LUIS, BuyTicket.Read(id=opened.id))

    _call(sales, ANA, HoldPurchase(id=opened.id, version=moved.version, seat="a1"))
    luis = _call(sales, LUIS, BuyTicket.Start())
    with pytest.raises(DomainError, match="a1 is held"):
        _call(sales, LUIS, HoldPurchase(id=luis.id, version=luis.version, seat="a1"))


def test_a_session_with_no_owner_is_one_entry_two_people_write():
    """`owned_by = ()` is everybody's: Luis reads what Ana started, and a stale version loses."""
    desk = _bus("tickets-shared")

    @desk.interaction
    class SharedNote(Interaction[PurchaseState]):
        owned_by = ()

        def write(self, dto: ValidatePurchase) -> None:
            self.state.seats = list(dto.seats)
            self.state.status = "quoted"

    opened = _call(desk, ANA, SharedNote.Start())
    _call(desk, ANA, ValidatePurchase(id=opened.id, version=opened.version, seats=["a"]))
    seen = _call(desk, LUIS, SharedNote.Read(id=opened.id))
    assert seen.state.seats == ["a"]
    with pytest.raises(EntryConflict):
        _call(desk, LUIS, ValidatePurchase(id=opened.id, version=opened.version, seats=["b"]))
    _call(desk, LUIS, ValidatePurchase(id=opened.id, version=seen.version, seats=["b"]))
    again = _call(desk, ANA, SharedNote.Read(id=opened.id))
    assert again.state.seats == ["b"]


def test_an_api_key_on_the_context_names_who_can_open_the_session():
    """The same key shares the entry. Another key does not see the id."""
    gate = _bus("tickets-api")

    @gate.interaction
    class ApiNote(Interaction[PurchaseState]):
        owned_by = ("api_key",)

        def write(self, dto: ValidatePurchase) -> None:
            self.state.seats = list(dto.seats)

    one = {"api_key": "partner-1"}
    other = {"api_key": "partner-2"}
    opened = _call(gate, one, ApiNote.Start())
    _call(gate, one, ValidatePurchase(id=opened.id, version=opened.version, seats=["a"]))
    seen = _call(gate, one, ApiNote.Read(id=opened.id))
    assert seen.state.seats == ["a"]
    with pytest.raises(InteractionNotFound):
        _call(gate, other, ApiNote.Read(id=opened.id))


def test_without_an_entity_or_a_graph_a_write_is_legal_and_the_contract_names_the_session():
    """No transitions: hold runs from the start. The contract groups the methods on the class."""
    sales = _bus("tickets-open")

    @sales.interaction
    class OpenTicket(Interaction[PurchaseState]):
        def hold(self, dto: HoldPurchase) -> str:
            self.state.seats = [dto.seat]
            self.state.status = "held"
            return dto.seat

    opened = _call(sales, ANA, OpenTicket.Start())
    held = _call(sales, ANA, HoldPurchase(id=opened.id, version=opened.version, seat="a1"))
    assert held.result == "a1"
    assert held.state.status == "held"

    model = metamodel_of(sales, events=False)
    assert "interactions" in model
    assert model["interactions"]["OpenTicket"]["state"] == "PurchaseState"
    assert model["interactions"]["OpenTicket"]["transitions"] == {}
    hold = model["operations"]["tickets-open.HoldPurchase"]
    assert hold["entities"] == []
    assert hold["interaction"] == "OpenTicket"
    assert hold["member"] == "hold"
    assert hold["query"] is False
    read = model["operations"]["tickets-open.OpenTicketRead"]
    assert read["member"] == "read"
    assert read["query"] is True
    assert "validatePurchase" not in model["operations"]


def test_a_graph_refuses_what_it_does_not_list_and_release_and_sweep_still_run():
    """`release` is how you leave, from any status. Past `expires`, `sweep` calls it once."""
    sales = _bus("tickets-graph")

    @sales.interaction
    class SeatHold(Interaction[PurchaseState]):
        transitions = {"new": {"quote"}, "quoted": {"hold"}}
        expires = timedelta(seconds=30)

        def quote(self, dto: ValidatePurchase) -> None:
            self.state.status = "quoted"
            self.state.seats = list(dto.seats)

        def hold(self, dto: HoldPurchase) -> None:
            self.state.status = "held"
            self.state.seats = [dto.seat]

        def release(self, dto: ReleasePurchase) -> None:
            self.state.status = "released"
            self.state.seats = []

    opened = _call(sales, ANA, SeatHold.Start())
    with pytest.raises(DomainError, match="hold"):
        _call(sales, ANA, HoldPurchase(id=opened.id, version=opened.version, seat="a1"))
    left = _call(sales, ANA, ReleasePurchase(id=opened.id, version=opened.version))
    assert left.state.status == "released"

    quoted = _call(sales, ANA, SeatHold.Start())
    moved = _call(
        sales, ANA, ValidatePurchase(id=quoted.id, version=quoted.version, seats=["a1"])
    )
    held = _call(sales, ANA, HoldPurchase(id=quoted.id, version=moved.version, seat="a1"))
    assert held.state.status == "held"

    expiring = _call(sales, ANA, SeatHold.Start())
    later = datetime.now(UTC) + timedelta(hours=1)
    with sales.context(ANA):
        released = SeatHold.sweep(sales, now=later)
        assert expiring.id in released
        assert SeatHold.sweep(sales, now=later + timedelta(hours=1)) == []
    seen = _call(sales, ANA, SeatHold.Read(id=expiring.id))
    assert seen.state.status == "released"


def test_continue_with_runs_one_use_case_on_the_bus_after_the_session_is_saved():
    """Before `save`, or twice, is the developer's mistake. After `save`, the use case runs."""
    sales = _bus("tickets-continue")
    ran: list[str] = []

    class CommandClose(DataTransferObject):
        session_id: str

    class Closed(DataTransferObject):
        ok: bool

    @sales.feature(CommandClose)
    class ClosePurchase(Feature):
        def execute(self, dto: CommandClose) -> Closed:
            ran.append(dto.session_id)
            return Closed(ok=True)

    class ConfirmPurchase(InteractionCommand):
        pass

    @sales.interaction
    class Checkout(Interaction[PurchaseState]):
        def confirm(self, dto: ConfirmPurchase) -> Closed:
            self.state.status = "closed"
            self.save()
            closed = self.continue_with(CommandClose(session_id=dto.id or ""), Closed)
            self.continue_with(CommandClose(session_id="again"), Closed)
            return closed

    opened = _call(sales, ANA, Checkout.Start())
    with pytest.raises(ProgrammingError, match="once"):
        _call(sales, ANA, ConfirmPurchase(id=opened.id, version=opened.version))
    assert ran == [opened.id]

    bare = _bus("tickets-continue-early")

    class EarlyPurchase(InteractionCommand):
        pass

    @bare.feature(CommandClose)
    class CloseEarly(Feature):
        def execute(self, dto: CommandClose) -> Closed:
            ran.append("early")
            return Closed(ok=False)

    @bare.interaction
    class EarlyCheckout(Interaction[PurchaseState]):
        def early(self, dto: EarlyPurchase) -> None:
            self.continue_with(CommandClose(session_id="early"), Closed)

    started = _call(bare, ANA, EarlyCheckout.Start())
    with pytest.raises(ProgrammingError, match="save"):
        _call(bare, ANA, EarlyPurchase(id=started.id, version=started.version))
    assert ran == [opened.id]


def test_a_closed_says_is_refused_and_a_session_without_release_is_dropped():
    """`says` is a token the class lists. With no `release`, expiry drops the entry."""
    sales = _bus("tickets-says")

    @sales.interaction
    class Watching(Interaction[PurchaseState]):
        says = frozenset({"picking"})
        expires = timedelta(seconds=30)

    opened = _call(sales, ANA, Watching.Start())
    _call(sales, ANA, Watching.Heartbeat(id=opened.id, client_id="phone", says="picking"))
    with pytest.raises(DomainError, match="picking"):
        _call(
            sales,
            ANA,
            Watching.Heartbeat(id=opened.id, client_id="phone", says="a long note"),
        )
    with sales.context(ANA):
        assert Watching.sweep(sales, now=datetime.now(UTC) + timedelta(hours=1)) == [
            opened.id
        ]
        with pytest.raises(InteractionNotFound):
            sales(Watching.Read(id=opened.id))


def test_a_long_says_is_refused_and_a_quiet_client_is_no_longer_present():
    """`says` longer than a token is a client error. A ttl already past drops the client
    without sleeping."""
    sales = _bus("tickets-presence")

    @sales.interaction
    class Watching(Interaction[PurchaseState]):
        presence_ttl = timedelta(seconds=-1)

    opened = _call(sales, ANA, Watching.Start())
    with pytest.raises(ClientError, match="says"):
        _call(
            sales,
            ANA,
            Watching.Heartbeat(id=opened.id, client_id="phone", says="x" * 81),
        )
    spoken = _call(
        sales, ANA, Watching.Heartbeat(id=opened.id, client_id="phone", says="picking")
    )
    assert spoken.version == opened.version
    here = _call(sales, ANA, Watching.Presence(id=opened.id))
    assert here.result == []


def test_two_contexts_with_the_same_class_name_do_not_share_the_entry():
    """One process, one store. `sales.Checkout` and `billing.Checkout` are two sessions."""
    store = InMemoryContexts()
    sales = UseFramework("sales", log_after_execution=False)
    billing = UseFramework("billing", log_after_execution=False)
    sales.store_context_in(store)
    billing.store_context_in(store)

    def sales_checkout() -> type[Interaction[PurchaseState]]:
        @sales.interaction
        class Checkout(Interaction[PurchaseState]):
            """Sales' checkout. Same class name as billing's, on purpose."""

        return Checkout

    def billing_checkout() -> type[Interaction[PurchaseState]]:
        @billing.interaction
        class Checkout(Interaction[PurchaseState]):
            """Billing's checkout."""

        return Checkout

    sales_session = sales_checkout()
    billing_session = billing_checkout()
    opened = _call(sales, ANA, sales_session.Start())
    other = _call(billing, ANA, billing_session.Start())
    assert _call(sales, ANA, sales_session.Read(id=opened.id)).state.status == "new"
    assert _call(billing, ANA, billing_session.Read(id=other.id)).id == other.id
    with pytest.raises(InteractionNotFound):
        _call(billing, ANA, billing_session.Read(id=opened.id))


def test_a_class_belongs_to_one_context_and_a_heartbeat_names_the_client():
    """The class attribute is one context. A heartbeat that names no client is refused
    when the class is registered, not later with a missing attribute."""
    sales = _bus("sales-owned")
    billing = _bus("billing-owned")

    @sales.interaction
    class Desk(Interaction[PurchaseState]):
        """One context's desk."""

    with pytest.raises(ProgrammingError, match="sales-owned"):
        billing.interaction(Desk)

    with pytest.raises(ProgrammingError, match="HeartbeatCall"):

        @sales.interaction
        class Pulse(Interaction[PurchaseState]):
            def heartbeat(self, dto: InteractionCommand) -> None:
                """A heartbeat that forgot the client."""


def test_an_expired_session_answers_only_release():
    """Past `expires`, a read and a heartbeat do not see the entry. `release` still does."""
    sales = _bus("tickets-expired")

    @sales.interaction
    class SeatHold(Interaction[PurchaseState]):
        expires = timedelta(seconds=-1)

        def release(self, dto: ReleasePurchase) -> None:
            self.state.status = "released"

    opened = _call(sales, ANA, SeatHold.Start())
    with pytest.raises(InteractionNotFound):
        _call(sales, ANA, SeatHold.Read(id=opened.id))
    with pytest.raises(InteractionNotFound):
        _call(sales, ANA, SeatHold.Heartbeat(id=opened.id, client_id="phone"))
    left = _call(sales, ANA, ReleasePurchase(id=opened.id, version=opened.version))
    assert left.state.status == "released"


def test_writing_the_same_state_again_does_not_move_the_version():
    """A retry of the same write leaves the version the other device already read."""
    sales = _bus("tickets-same")

    @sales.interaction
    class Note(Interaction[PurchaseState]):
        def write(self, dto: ValidatePurchase) -> None:
            self.state.seats = list(dto.seats)

        def _aside(self, dto: ValidatePurchase) -> None:
            """A helper. Not an operation."""

    opened = _call(sales, ANA, Note.Start())
    once = _call(
        sales, ANA, ValidatePurchase(id=opened.id, version=opened.version, seats=["a"])
    )
    twice = _call(
        sales, ANA, ValidatePurchase(id=opened.id, version=once.version, seats=["a"])
    )
    assert twice.version == once.version
    assert twice.state.seats == ["a"]
    names = metamodel_of(sales, events=False)["operations"]
    assert "tickets-same.ValidatePurchase" in names
    assert not any(name.endswith("Aside") or ".aside" in name for name in names)


def test_a_fresh_generation_still_reads_the_open_session():
    """`fresh()` is the next generation. The session stays in the store it already used."""
    sales = _bus("tickets-fresh")

    @sales.interaction
    class Note(Interaction[PurchaseState]):
        def write(self, dto: ValidatePurchase) -> None:
            self.state.seats = list(dto.seats)

    opened = _call(sales, ANA, Note.Start())
    written = _call(
        sales, ANA, ValidatePurchase(id=opened.id, version=opened.version, seats=["a"])
    )
    generation = sales.fresh()
    seen = _call(generation, ANA, Note.Read(id=opened.id))
    assert seen.version == written.version
    assert seen.state.seats == ["a"]
