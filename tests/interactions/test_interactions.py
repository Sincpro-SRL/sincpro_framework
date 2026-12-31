"""One place for a process several calls build: the state in the context store, the methods on
the bus.

Whose an interaction is comes from the context of the call. The default is one user;
`Owner.BY_TENANT` everybody's in the tenant; `()` everybody's; `("api_key",)` whoever the call
names with that key. Two writers of one version: the second loses. A seat two people want is a
Feature, not a shared state.
"""

from datetime import UTC, datetime, timedelta
from typing import Any, Generic, Required, TypedDict, TypeVar

import pytest
from pydantic import Field

from sincpro_framework import BoundedContext, DataTransferObject, Feature
from sincpro_framework.context import ContextKey, Owner
from sincpro_framework.context.adapters.stores import InMemoryContexts, KeyValueContexts
from sincpro_framework.context.domain.exceptions import EntryConflict
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.ddd.exceptions import DomainError
from sincpro_framework.exceptions import ClientError, ProgrammingError
from sincpro_framework.interactions import (
    Concurrency,
    Interaction,
    InteractionAnswer,
    InteractionCommand,
    InteractionNotFound,
    InteractionRefused,
    Sweep,
    TransitionNotAllowed,
)
from sincpro_framework.introspection.metamodel import metamodel_of

ANA = {"user_id": "ana"}
LUIS = {"user_id": "luis"}
HELD: set[str] = set()


def _bus(name: str) -> BoundedContext:
    """A bus whose interactions stay in this test, not in the process store."""
    bus = BoundedContext(name, log_after_execution=False)
    bus.store_context_in(InMemoryContexts())
    return bus


def _call(bus: BoundedContext, who: dict[str, str], dto: DataTransferObject) -> Any:
    """Run `dto` as `who`. The envelope is the generated answer model."""
    with bus.context(who):
        return bus(dto)


class Quote(DataTransferObject):
    """What quoting a seat answers."""

    total: int


class CommandQuote(DataTransferObject):
    """Ask what the seats cost. The interaction does not price them itself."""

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
    """Hold one seat for this interaction."""

    seat: str


class ReleasePurchase(InteractionCommand):
    """Leave, and give back what the interaction held."""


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
        @sales.interaction.operation
        def validate(self, dto: ValidatePurchase) -> Quote:
            quote = self.feature_bus(CommandQuote(seats=dto.seats), Quote)
            self.state.seats = list(dto.seats)
            self.state.total = quote.total
            self.state.status = "quoted"
            return quote

        @sales.interaction.operation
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
        sales, ANA, BuyTicket.Heartbeat(id=opened.id, client_id="phone", activity="picking")
    )
    assert beat.version == quoted.version
    present = _call(sales, ANA, BuyTicket.Presence(id=opened.id))
    assert present.version == quoted.version
    assert [(one.client_id, one.user, one.activity) for one in present.result] == [
        ("phone", "ana", "picking")
    ]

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


def test_an_interaction_with_no_owner_is_one_entry_two_people_write():
    """`owned_by = ()` is everybody's: Luis reads what Ana started, and a stale version loses."""
    desk = _bus("tickets-shared")

    @desk.interaction
    class SharedNote(Interaction[PurchaseState]):
        owned_by = ()

        @desk.interaction.operation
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


def test_an_api_key_on_the_context_names_who_can_open_the_interaction():
    """The same key shares the entry. Another key does not see the id."""
    gate = _bus("tickets-api")

    @gate.interaction
    class ApiNote(Interaction[PurchaseState]):
        owned_by = ("api_key",)

        @gate.interaction.operation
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


def test_without_an_entity_or_a_graph_a_write_is_legal_and_the_contract_names_the_class():
    """No transitions: hold runs from the start. The contract groups the methods on the class,
    and each answers a typed envelope of its own."""
    sales = _bus("tickets-open")

    @sales.interaction
    class OpenTicket(Interaction[PurchaseState]):
        @sales.interaction.operation
        def hold(self, dto: HoldPurchase) -> str:
            self.state.seats = [dto.seat]
            self.state.status = "held"
            return dto.seat

    opened = _call(sales, ANA, OpenTicket.Start())
    held = _call(sales, ANA, HoldPurchase(id=opened.id, version=opened.version, seat="a1"))
    assert held.result == "a1"
    assert held.state.status == "held"
    assert isinstance(held, InteractionAnswer)
    assert type(held).__name__ == "OpenTicketHoldAnswer"

    model = metamodel_of(sales, events=False)
    assert model["interactions"]["OpenTicket"] == {
        "state": "PurchaseState",
        "owned_by": ["tenant_id", "tenant_ids", "user_id"],
        "concurrency": "versioned",
        "transitions": {},
        "expires": None,
        "operations": [
            "tickets-open.HoldPurchase",
            "tickets-open.OpenTicketHeartbeat",
            "tickets-open.OpenTicketList",
            "tickets-open.OpenTicketPresence",
            "tickets-open.OpenTicketRead",
            "tickets-open.OpenTicketStart",
        ],
    }
    hold = model["operations"]["tickets-open.HoldPurchase"]
    assert hold["entities"] == []
    assert hold["interaction"] == "OpenTicket"
    assert hold["member"] == "hold"
    assert hold["query"] is False
    read = model["operations"]["tickets-open.OpenTicketRead"]
    assert read["member"] == "read"
    assert read["query"] is True
    assert "validatePurchase" not in model["operations"]


def test_a_graph_refuses_what_it_does_not_list_and_release_ends_the_interaction():
    """`release` is how you leave, from any status, once: after it the interaction is read,
    never written, and a second release runs nothing. Past `expires`, `sweep` calls it, and
    a later sweep drops what was released."""
    sales = _bus("tickets-graph")

    @sales.interaction
    class SeatHold(Interaction[PurchaseState]):
        transitions = {"new": {"quote"}, "quoted": {"hold"}}
        expires = timedelta(seconds=30)

        @sales.interaction.operation
        def quote(self, dto: ValidatePurchase) -> None:
            self.state.status = "quoted"
            self.state.seats = list(dto.seats)

        @sales.interaction.operation
        def hold(self, dto: HoldPurchase) -> None:
            self.state.status = "held"
            self.state.seats = [dto.seat]

        @sales.interaction.operation
        def release(self, dto: ReleasePurchase) -> None:
            self.state.status = "released"
            self.state.seats = []

    opened = _call(sales, ANA, SeatHold.Start())
    with pytest.raises(TransitionNotAllowed, match="hold"):
        _call(sales, ANA, HoldPurchase(id=opened.id, version=opened.version, seat="a1"))
    left = _call(sales, ANA, ReleasePurchase(id=opened.id, version=opened.version))
    assert left.state.status == "released"

    quoted = _call(sales, ANA, SeatHold.Start())
    moved = _call(
        sales, ANA, ValidatePurchase(id=quoted.id, version=quoted.version, seats=["a1"])
    )
    held = _call(sales, ANA, HoldPurchase(id=quoted.id, version=moved.version, seat="a1"))
    assert held.state.status == "held"

    with pytest.raises(TransitionNotAllowed, match="released"):
        _call(sales, ANA, ValidatePurchase(id=opened.id, version=left.version, seats=["a"]))
    again = _call(sales, ANA, ReleasePurchase(id=opened.id, version=left.version))
    assert again.version == left.version

    expiring = _call(sales, ANA, SeatHold.Start())
    later = datetime.now(UTC) + timedelta(hours=1)
    with sales.context(ANA):
        released = SeatHold.sweep(sales, now=later)
        assert expiring.id in released
    seen = _call(sales, ANA, SeatHold.Read(id=expiring.id))
    assert seen.state.status == "released"
    with sales.context(ANA):
        assert SeatHold.sweep(sales, now=later + timedelta(hours=1)) == []
    with pytest.raises(InteractionNotFound):
        _call(sales, ANA, SeatHold.Read(id=expiring.id))


def test_continue_with_runs_one_use_case_on_the_bus_once_the_state_is_stored():
    """With the state changed and not saved, or twice, is the developer's mistake. Stored, the
    use case runs."""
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
        @sales.interaction.operation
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
        @bare.interaction.operation
        def early(self, dto: EarlyPurchase) -> None:
            self.state.status = "closing"
            self.continue_with(CommandClose(session_id="early"), Closed)

    started = _call(bare, ANA, EarlyCheckout.Start())
    with pytest.raises(ProgrammingError, match="save"):
        _call(bare, ANA, EarlyPurchase(id=started.id, version=started.version))
    assert ran == [opened.id]


def test_a_closed_activity_is_refused_and_an_interaction_without_release_is_dropped():
    """`activity` is a token the class lists. With no `release`, expiry drops the entry."""
    sales = _bus("tickets-says")

    @sales.interaction
    class Watching(Interaction[PurchaseState]):
        activities = frozenset({"picking"})
        expires = timedelta(seconds=30)

    opened = _call(sales, ANA, Watching.Start())
    _call(sales, ANA, Watching.Heartbeat(id=opened.id, client_id="phone", activity="picking"))
    with pytest.raises(ClientError, match="picking"):
        _call(
            sales,
            ANA,
            Watching.Heartbeat(id=opened.id, client_id="phone", activity="a long note"),
        )
    with sales.context(ANA):
        assert Watching.sweep(sales, now=datetime.now(UTC) + timedelta(hours=1)) == [
            opened.id
        ]
        with pytest.raises(InteractionNotFound):
            sales(Watching.Read(id=opened.id))


def test_a_long_activity_is_refused_and_a_quiet_client_is_no_longer_present():
    """`activity` longer than a token is a client error. A ttl already past drops the client
    without sleeping."""
    sales = _bus("tickets-presence")

    @sales.interaction
    class Watching(Interaction[PurchaseState]):
        presence_ttl = timedelta(seconds=-1)

    opened = _call(sales, ANA, Watching.Start())
    with pytest.raises(ClientError, match="activity"):
        _call(
            sales,
            ANA,
            Watching.Heartbeat(id=opened.id, client_id="phone", activity="x" * 81),
        )
    spoken = _call(
        sales, ANA, Watching.Heartbeat(id=opened.id, client_id="phone", activity="picking")
    )
    assert spoken.version == opened.version
    here = _call(sales, ANA, Watching.Presence(id=opened.id))
    assert here.result == []


def test_two_contexts_with_the_same_class_name_do_not_share_the_entry():
    """One process, one store. `sales.Checkout` and `billing.Checkout` are two interactions."""
    store = InMemoryContexts()
    sales = BoundedContext("sales", log_after_execution=False)
    billing = BoundedContext("billing", log_after_execution=False)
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

    sales_checkout_class = sales_checkout()
    billing_checkout_class = billing_checkout()
    opened = _call(sales, ANA, sales_checkout_class.Start())
    other = _call(billing, ANA, billing_checkout_class.Start())
    assert _call(sales, ANA, sales_checkout_class.Read(id=opened.id)).state.status == "new"
    assert _call(billing, ANA, billing_checkout_class.Read(id=other.id)).id == other.id
    with pytest.raises(InteractionNotFound):
        _call(billing, ANA, billing_checkout_class.Read(id=opened.id))


def test_a_class_belongs_to_one_context_and_its_mistakes_are_said_when_it_is_written():
    """Registered on a second context, it is refused. A heartbeat that names no client, a
    graph naming a method the class lacks, and a class with no state are refused when Python
    reads the class — not on a client's first call."""
    sales = _bus("sales-owned")
    billing = _bus("billing-owned")

    @sales.interaction
    class Desk(Interaction[PurchaseState]):
        """One context's desk."""

    with pytest.raises(ProgrammingError, match="sales-owned"):
        billing.interaction(Desk)

    with pytest.raises(ProgrammingError, match="HeartbeatCall"):

        class Pulse(Interaction[PurchaseState]):
            def heartbeat(self, dto: InteractionCommand) -> None:
                """A heartbeat that forgot the client."""

    with pytest.raises(ProgrammingError, match="'pay'"):

        class Typo(Interaction[PurchaseState]):
            transitions = {"new": {"pay"}}

            def hold(self, dto: HoldPurchase) -> None:
                """The graph says pay; the class wrote hold."""

    StateT = TypeVar("StateT", bound=DataTransferObject)

    class Unstated(Interaction[StateT], Generic[StateT]):
        """A base still generic: no state, no operations."""

    with pytest.raises(ProgrammingError, match="declares no state"):
        sales.interaction(Unstated)


def test_an_expired_interaction_answers_only_release():
    """Past `expires`, a read and a heartbeat do not see the entry. `release` still does."""
    sales = _bus("tickets-expired")

    @sales.interaction
    class SeatHold(Interaction[PurchaseState]):
        expires = timedelta(seconds=-1)

        @sales.interaction.operation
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
        @sales.interaction.operation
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


def test_a_fresh_generation_still_reads_the_open_interaction():
    """`fresh()` is the next generation. The interaction stays in the store it already used."""
    sales = _bus("tickets-fresh")

    @sales.interaction
    class Note(Interaction[PurchaseState]):
        @sales.interaction.operation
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


def test_latest_takes_a_write_without_a_version_and_a_stale_one_still_loses():
    """`Concurrency.LATEST`: a client that tracks no version writes over what is stored now.
    One that sends an old version still loses: nothing is overwritten unseen."""
    board = _bus("tickets-latest")

    @board.interaction
    class Board(Interaction[PurchaseState]):
        owned_by = ()
        concurrency = Concurrency.LATEST

        @board.interaction.operation
        def write(self, dto: ValidatePurchase) -> None:
            self.state.seats = [*self.state.seats, *dto.seats]

    opened = _call(board, ANA, Board.Start())
    _call(board, ANA, ValidatePurchase(id=opened.id, seats=["a"]))
    added = _call(board, LUIS, ValidatePurchase(id=opened.id, seats=["b"]))
    assert added.state.seats == ["a", "b"]
    with pytest.raises(EntryConflict):
        _call(
            board, LUIS, ValidatePurchase(id=opened.id, version=opened.version, seats=["c"])
        )
    assert (
        metamodel_of(board, events=False)["interactions"]["Board"]["concurrency"] == "latest"
    )


def test_a_tenant_shares_one_interaction_and_may_join_says_who_takes_part():
    """`Owner.BY_TENANT`: Ana and Luis of acme open the same interaction; globex does not see
    it. `may_join` reads the stored state and keeps Luis out until Ana invites him."""
    ACME_ANA = {"tenant_id": "acme", "user_id": "ana"}
    ACME_LUIS = {"tenant_id": "acme", "user_id": "luis"}
    GLOBEX_ANA = {"tenant_id": "globex", "user_id": "ana"}

    class RoomState(DataTransferObject):
        guests: list[str] = Field(default_factory=list)

    class Invite(InteractionCommand):
        user: str

    class StartRoom(InteractionCommand):
        pass

    desk = _bus("tickets-tenant")

    @desk.interaction
    class Room(Interaction[RoomState]):
        owned_by = Owner.BY_TENANT

        @desk.interaction.operation
        def start(self, dto: StartRoom) -> None:
            self.state.guests = [str(self.context.get(ContextKey.USER_ID))]

        @desk.interaction.operation
        def invite(self, dto: Invite) -> None:
            self.state.guests = [*self.state.guests, dto.user]

        def may_join(self, dto: DataTransferObject) -> bool:
            return self.context.get(ContextKey.USER_ID) in self.state.guests

    opened = _call(desk, ACME_ANA, StartRoom())
    assert opened.state.guests == ["ana"]
    with pytest.raises(InteractionRefused):
        _call(desk, ACME_LUIS, Room.Read(id=opened.id))
    with pytest.raises(InteractionNotFound):
        _call(desk, GLOBEX_ANA, Room.Read(id=opened.id))
    _call(desk, ACME_ANA, Invite(id=opened.id, version=opened.version, user="luis"))
    seen = _call(desk, ACME_LUIS, Room.Read(id=opened.id))
    assert seen.state.guests == ["ana", "luis"]


def test_another_use_case_reads_the_state_the_interaction_stored():
    """`state_of` is how a Feature of the same context reads what the clients built: the owner
    in play's, none when it is not there. Changing it is one of the class's operations."""
    sales = _bus("tickets-state-of")

    class CommandTotal(DataTransferObject):
        interaction_id: str

    class Total(DataTransferObject):
        total: int | None

    @sales.interaction
    class Cart(Interaction[PurchaseState]):
        @sales.interaction.operation
        def quote(self, dto: ValidatePurchase) -> None:
            self.state.total = len(dto.seats) * 10

    @sales.feature(CommandTotal)
    class ReadTotal(Feature):
        def execute(self, dto: CommandTotal) -> Total:
            state = Cart.state_of(dto.interaction_id)
            return Total(total=None if state is None else state.total)

    opened = _call(sales, ANA, Cart.Start())
    _call(
        sales, ANA, ValidatePurchase(id=opened.id, version=opened.version, seats=["a", "b"])
    )
    assert _call(sales, ANA, CommandTotal(interaction_id=opened.id)).total == 20
    assert _call(sales, LUIS, CommandTotal(interaction_id=opened.id)).total is None


def test_a_project_base_stays_generic_and_its_subclass_is_the_interaction():
    """A bounded context's own base, `SalesInteraction[StateT]`, adds what all of its
    interactions share; the concrete class names the state and inherits the methods."""
    sales = _bus("tickets-base")
    StateT = TypeVar("StateT", bound=DataTransferObject)

    class SalesInteraction(Interaction[StateT], Generic[StateT]):
        owned_by = ()

        def release(self, dto: ReleasePurchase) -> None:
            self.state.status = "released"  # type: ignore[attr-defined]

    @sales.interaction
    class Ticket(SalesInteraction[PurchaseState]):
        @sales.interaction.operation
        def quote(self, dto: ValidatePurchase) -> None:
            self.state.status = "quoted"

    assert {step.member for step in Ticket.declaration.steps.values()} == {
        "start",
        "read",
        "heartbeat",
        "presence",
        "list",
        "release",
        "quote",
    }
    opened = _call(sales, ANA, Ticket.Start())
    quoted = _call(
        sales, LUIS, ValidatePurchase(id=opened.id, version=opened.version, seats=[])
    )
    left = _call(sales, ANA, ReleasePurchase(id=opened.id, version=quoted.version))
    assert left.state.status == "released"


def test_a_second_device_lists_what_the_first_one_started():
    """`list` is generated: the owner's open interactions, the newest first — not another
    owner's, not a released one, not one `may_join` keeps the caller out of."""
    sales = _bus("tickets-list")

    @sales.interaction
    class Cart(Interaction[PurchaseState]):
        @sales.interaction.operation
        def quote(self, dto: ValidatePurchase) -> None:
            self.state.seats = list(dto.seats)

        @sales.interaction.operation
        def release(self, dto: ReleasePurchase) -> None:
            self.state.status = "released"

        def may_join(self, dto: DataTransferObject) -> bool:
            return self.state.status != "hidden"

    first = _call(sales, ANA, Cart.Start())
    second = _call(sales, ANA, Cart.Start())
    _call(sales, ANA, ValidatePurchase(id=first.id, version=first.version, seats=["a"]))
    left = _call(sales, ANA, Cart.Start())
    _call(sales, ANA, ReleasePurchase(id=left.id, version=left.version))
    _call(sales, LUIS, Cart.Start())

    listed = _call(sales, ANA, Cart.List())
    assert [item.id for item in listed.items] == [first.id, second.id]
    assert listed.items[0].state.seats == ["a"]
    assert type(listed).__name__ == "CartListAnswer"
    assert metamodel_of(sales, events=False)["operations"]["tickets-list.CartList"]["query"]


def test_a_start_that_names_its_id_opens_it_or_joins_it():
    """Two people of one company reach one process by a name they share: the first start
    opens it and runs `start`; the second joins it, runs nothing, and sees the same state."""
    desk = _bus("tickets-join")
    ACME_ANA = {"tenant_id": "acme", "user_id": "ana"}
    ACME_LUIS = {"tenant_id": "acme", "user_id": "luis"}
    started: list[str] = []

    class StartDues(InteractionCommand):
        pass

    @desk.interaction
    class Dues(Interaction[PurchaseState]):
        owned_by = Owner.BY_TENANT

        @desk.interaction.operation
        def start(self, dto: StartDues) -> None:
            started.append(str(self.context.get(ContextKey.USER_ID)))
            self.state.status = "drafting"

    opened = _call(desk, ACME_ANA, StartDues(id="dues-2026-12"))
    joined = _call(desk, ACME_LUIS, StartDues(id="dues-2026-12"))
    assert (opened.id, joined.id) == ("dues-2026-12", "dues-2026-12")
    assert joined.version == opened.version
    assert joined.state.status == "drafting"
    assert started == ["ana"]
    other = _call(desk, ACME_LUIS, StartDues())
    assert other.id != "dues-2026-12"


def test_a_cron_sweeps_every_owner_and_each_release_runs_as_its_owner():
    """With no user in play, `sweep` gives back what every user still holds — Luis never came
    back. Each `release` runs in its owner's context. `Sweep.OWNER_IN_PLAY` sweeps one."""
    sales = _bus("tickets-sweep-all")

    class HoldState(DataTransferObject):
        status: str = "new"
        released_by: str = ""

    @sales.interaction
    class SeatHold(Interaction[HoldState]):
        expires = timedelta(seconds=30)

        @sales.interaction.operation
        def release(self, dto: ReleasePurchase) -> None:
            self.state.status = "released"
            self.state.released_by = str(self.context.get(ContextKey.USER_ID))

    ana = _call(sales, ANA, SeatHold.Start())
    luis = _call(sales, LUIS, SeatHold.Start())
    later = datetime.now(UTC) + timedelta(seconds=10)
    assert SeatHold.sweep(sales, now=later) == []

    much_later = datetime.now(UTC) + timedelta(minutes=5)
    with sales.context(ANA):
        assert SeatHold.sweep(sales, now=much_later, scope=Sweep.OWNER_IN_PLAY) == [ana.id]
    assert SeatHold.sweep(sales, now=much_later) == [luis.id]
    with sales.context(LUIS):
        released = SeatHold.state_of(luis.id)
    assert released is not None
    assert (released.status, released.released_by) == ("released", "luis")


def test_an_interaction_reads_the_dependencies_of_its_bounded_context():
    """An interaction is an ApplicationService: the bus injects its dependencies, and a
    context's own base types them."""
    sales = _bus("tickets-deps")

    class Prices:
        def of(self, seats: list[str]) -> int:
            return 15 * len(seats)

    sales.add_dependency("prices", Prices())

    class SalesDependencies:
        """The context's dependencies, typed — `infrastructure/dependencies.py`."""

        prices: Prices

    StateT = TypeVar("StateT", bound=DataTransferObject)

    class SalesInteraction(Interaction[StateT], SalesDependencies, Generic[StateT]):
        """The context's base: every interaction of sales reads `self.prices`, typed."""

    @sales.interaction
    class Priced(SalesInteraction[PurchaseState]):
        @sales.interaction.operation
        def quote(self, dto: ValidatePurchase) -> int:
            self.state.total = self.prices.of(dto.seats)
            return self.state.total

    opened = _call(sales, ANA, Priced.Start())
    quoted = _call(
        sales, ANA, ValidatePurchase(id=opened.id, version=opened.version, seats=["a", "b"])
    )
    assert (quoted.result, quoted.state.total) == (30, 30)


class ShopContext(TypedDict, total=False):
    """A bus that types its context: a tenant always, a user when there is one."""

    tenant_id: Required[str]
    user_id: str


def test_on_a_shared_key_value_store_presence_list_and_a_sweep_of_every_owner_work():
    """`KeyValueContexts` — what Redis is — writes a context through its codec, one level of
    simple values. Presence and the owners index are nested: they live as JSON in the store's
    key-value section, so a heartbeat is seen and a cron sweeps every owner. A typed context
    with a required tenant never sees a key the start did not have, nor an empty scope."""
    sales = BoundedContext("tickets-kv", log_after_execution=False)
    sales.store_context_in(KeyValueContexts(InMemoryKeyValue()))
    sales.context_schema(ShopContext)
    ana = {"tenant_id": "acme", "user_id": "ana"}
    luis = {"tenant_id": "acme", "user_id": "luis"}

    class HoldState(DataTransferObject):
        status: str = "new"
        released_by: str = ""

    @sales.interaction
    class SeatHold(Interaction[HoldState]):
        expires = timedelta(seconds=30)

        @sales.interaction.operation
        def release(self, dto: ReleasePurchase) -> None:
            self.state.status = "released"
            self.state.released_by = str(self.context.get(ContextKey.USER_ID))

    opened = _call(sales, ana, SeatHold.Start())
    other = _call(sales, luis, SeatHold.Start())
    _call(sales, ana, SeatHold.Heartbeat(id=opened.id, client_id="phone", activity="paying"))
    here = _call(sales, ana, SeatHold.Presence(id=opened.id))
    assert [(one.client_id, one.activity) for one in here.result] == [("phone", "paying")]
    assert [item.id for item in _call(sales, ana, SeatHold.List()).items] == [opened.id]

    later = datetime.now(UTC) + timedelta(minutes=5)
    assert sorted(SeatHold.sweep(sales, now=later)) == sorted([opened.id, other.id])
    with sales.context(luis):
        released = SeatHold.state_of(other.id)
    assert released is not None and released.released_by == "luis"


def test_only_the_methods_marked_are_operations_and_a_forgotten_mark_is_named():
    """`@bus.interaction.operation` says what a client may call; an unmarked method is the
    class's own. One that takes an interaction's call is named by `find_interaction_problems`, and a mark
    from another bus is refused."""
    from sincpro_framework.interactions import find_interaction_problems

    sales = _bus("sales-marked")
    billing = _bus("billing-marked")

    @sales.interaction
    class Basket(Interaction[PurchaseState]):
        @sales.interaction.operation
        def hold(self, dto: HoldPurchase) -> int:
            return self.priced([dto.seat])

        def priced(self, seats: list[str]) -> int:
            return 10 * len(seats)

        def forgotten(self, dto: ValidatePurchase) -> None:
            """Takes a call, carries no mark."""

    members = {step.member for step in Basket.declaration.steps.values()}
    assert "hold" in members and not {"priced", "forgotten"} & members
    assert Basket.declaration.unmarked == ("forgotten",)
    assert find_interaction_problems(sales) == [
        "sales-marked.Basket.forgotten takes an interaction's call but is no operation: mark "
        "it @sales-marked.interaction.operation, or it is a method only the class calls"
    ]

    with pytest.raises(ProgrammingError, match="marked by sales-marked"):

        @billing.interaction
        class Till(Interaction[PurchaseState]):
            @sales.interaction.operation
            def hold(self, dto: HoldPurchase) -> None:
                """Marked by the wrong bus."""
