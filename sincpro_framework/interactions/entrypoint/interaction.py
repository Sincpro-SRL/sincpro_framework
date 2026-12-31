"""`Interaction`: one class a client drives, its state in the context store, its methods on the
bus.

The instance is shared by every call, as a Feature's is. What one call holds — its state, its
version — lives in a context variable for that call only, so two clients calling at once never
see each other's state half-written.
"""

from collections.abc import Mapping
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, ClassVar, Generic, cast

from sincpro_framework.common.ids import new_entity_id
from sincpro_framework.common.naming import kebab
from sincpro_framework.common.scoping import ScopedValue
from sincpro_framework.context import ContextKey, Owner, StoreSection, use_context
from sincpro_framework.context.entrypoint.bus_store import notices_of
from sincpro_framework.interactions.adapters.entries import InteractionEntries
from sincpro_framework.interactions.domain import exceptions
from sincpro_framework.interactions.domain.call import Call
from sincpro_framework.interactions.domain.calls import (
    HeartbeatCall,
    InteractionCommand,
    InteractionQuery,
    StateT,
)
from sincpro_framework.interactions.domain.declaration import (
    Concurrency,
    InteractionDeclaration,
    OnExpired,
    Sweep,
    Turns,
    declaration_of,
)
from sincpro_framework.interactions.domain.method import MethodKind
from sincpro_framework.interactions.services import operations, sweeping
from sincpro_framework.sincpro_abstractions import ApplicationService, DataTransferObject
from sincpro_framework.sincpro_logger import logger

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext
    from sincpro_framework.interactions.domain.events import InteractionEvent

_running: ContextVar[Call | None] = ContextVar("sincpro_interaction_call", default=None)

_from_server: ContextVar[bool] = ContextVar("sincpro_interaction_from_server", default=False)
"""Whether the call in progress came from the server — `signal`, a timer, the sweep —, which
writes over the latest state without a version a client read."""


def _in_play(name: str) -> Call:
    """The call running now. Outside one of the class's operations there is none."""
    call = _running.get()
    if call is None:
        raise exceptions.ProgrammingError(f"{name} is there only while an operation runs")
    return call


class Interaction(ApplicationService, Generic[StateT]):
    """One place for a process several calls build: its state, and every operation on it.

        @sales.interaction
        class BuyTicket(Interaction[PurchaseState]):
            @sales.interaction.operation
            def validate(self, dto: ValidatePurchase) -> Quote:
                quote = self.feature_bus(CommandQuote(seats=dto.seats), Quote)
                self.state.seats, self.state.total = dto.seats, quote.total
                return quote

    Each method marked `@sales.interaction.operation` is an operation, `sales.ValidatePurchase`
    on the bus and `validate` on a client's session; an unmarked method is the class's own. `self.state` is the shared state:
    change it, and the base stores it when the method returns. `start`, `read`, `heartbeat`,
    `presence` and `list` are methods of this base, generated when the class does not write
    them (`BuyTicket.Start`, …); `history` too, for a class that keeps one. A `start` that
    names an id opens it, or joins it when it is already open. Served as a resource
    (`@rest.resource("/tickets")`), each takes its route from `resource_route`.

    What the class body may declare:

    - `owned_by` — whose an interaction is, by the keys of the call's context. The default is
      one user within a tenant: their phone and their desktop share it. `Owner.BY_TENANT` is
      everybody's in the tenant; `()` everybody's.
    - `concurrency` — `Concurrency.VERSIONED` (a write sends the version it read) or
      `Concurrency.LATEST` (it may leave it out).
    - `transitions` — `{status: {method, …}}`, the writes allowed from each `state.status`.
      Without it every write runs in any order. A read, `release` and presence are never gated.
    - `expires` — past it, only `release` sees the interaction, and `sweep` calls it.
    - `presence_ttl`, `activities` — how long a heartbeat counts, and the tokens its
      `activity` may be.
    - `turns` — `Turns.ONE_AT_A_TIME` (each write waits for the one running, up to
      `turn_timeout`) or `Turns.CONCURRENT`.
    - `on_expired` — what a `start` naming an expired id does: `OnExpired.RESTART` or `REFUSE`.
    - `history` — how many writes to remember (version, method, who, when, fields), answered
      by a generated `history` operation. None by default.

    Every stored write is an `InteractionEvent` handed to `on_event` once the call answered:
    publish it, log it, push it to a screen.

    Beyond a client's calls: `schedule(after, dto)` inside a write runs `dto` on the interaction
    later, fired by `sweep`; `signal(billing, dto)` runs a write from anywhere that knows the id —
    an event subscriber, a webhook — as the interaction's owner, over its latest state.

    Read in the class body, when Python reads the class: a setting changed afterwards is not
    seen.
    """

    owned_by: ClassVar[tuple[str, ...]] = Owner.BY_TENANT_AND_USER
    concurrency: ClassVar[Concurrency] = Concurrency.VERSIONED
    transitions: ClassVar[Mapping[str, set[str]] | None] = None
    expires: ClassVar[timedelta | None] = None
    presence_ttl: ClassVar[timedelta] = timedelta(seconds=15)
    activities: ClassVar[frozenset[str] | None] = None
    turns: ClassVar[Turns] = Turns.ONE_AT_A_TIME
    turn_timeout: ClassVar[timedelta] = timedelta(seconds=10)
    on_expired: ClassVar[OnExpired] = OnExpired.RESTART
    history: ClassVar[int] = 0
    bounded_context: ClassVar[str | None] = None
    """The bounded context the class is registered on — `@billing.interaction` says it."""
    declaration: ClassVar[InteractionDeclaration]
    """What the class declares: its state, its operations and the settings above."""
    Start: ClassVar[type[InteractionCommand]]
    Read: ClassVar[type[InteractionQuery]]
    Heartbeat: ClassVar[type[HeartbeatCall]]
    Presence: ClassVar[type[InteractionQuery]]
    List: ClassVar[type[DataTransferObject]]
    History: ClassVar[type[InteractionQuery]]

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Read what the class declares (`declaration_of`) and publish the DTOs of the
        operations the base answers for it. A base still generic declares nothing."""
        super().__init_subclass__(**kwargs)
        declaration = declaration_of(cls, Interaction)
        if declaration is None:
            return
        cls.declaration = declaration
        for step in declaration.steps.values():
            if step.method is None:
                setattr(cls, step.member.title(), step.dto)

    @classmethod
    def _entries(cls, bounded_context: "BoundedContext | None" = None) -> InteractionEntries:
        """The interactions of this class for the owner in play — on the store `bounded_context`
        saves its interactions on and told on its notices, else the context in play's. Named by
        the bounded context too, so `sales.Checkout` and `billing.Checkout` never share an
        entry.
        """
        if not cls.bounded_context:
            raise exceptions.ProgrammingError(
                f"{cls.__name__} is not registered on a bus: @bounded_context.interaction"
            )
        context = use_context()
        if bounded_context is None:
            store = context.store_in_use(section=StoreSection.INTERACTIONS)
            notices = context.notices()
        else:
            store = bounded_context.store(StoreSection.INTERACTIONS)
            notices = notices_of(bounded_context)
        return InteractionEntries(
            store,
            notices,
            context,
            cls.declaration.owned_by,
            f"{cls.bounded_context}.{cls.__name__}",
        )

    def may_join(self, dto: DataTransferObject) -> bool:
        """Whether this caller takes part in the interaction it named — `self.state` is the
        stored one. Everybody its owner lets in, unless the project says otherwise:

            def may_join(self, dto) -> bool:
                return self.context.get(ContextKey.USER_ID) in self.state.guests
        """
        return True

    def on_event(self, event: "InteractionEvent") -> None:
        """What the class does with each stored write — started, changed by a client, signaled
        by the server, released —, once the call answered. Nothing by default:

            def on_event(self, event: InteractionEvent) -> None:
                self.publisher.publish(event)

        A failure here is logged and never undoes the write: it is already stored.
        """

    def _told(self, calls: list[Call]) -> None:
        """Hand every event the calls stored to `on_event`, in the order they were stored."""
        for call in calls:
            for event in call.events:
                try:
                    self.on_event(event)
                except Exception as error:  # noqa: BLE001 - stored already; the log holds it
                    logger.error(
                        f"{type(self).__name__}.on_event failed for {event.change} "
                        f"{event.entity_id} v{event.version}: {error!r}"
                    )

    def _run(self, call: Call, function: Any, dto: DataTransferObject) -> Any:
        """Run `function(dto)` with `call` in play, so `self.state` is the call's. The
        execution's context names the interaction, for a log or a span."""
        with ScopedValue(_running, call):
            self.context[ContextKey.INTERACTION_CONTEXT] = {
                "interaction": type(self).__name__,
                "id": call.interaction_id,
            }
            return None if function is None else function(dto)

    def _perform(self, call: Call, dto: DataTransferObject) -> Any:
        """Run the method the call's operation names, when the class wrote one."""
        method = call.step.method
        return self._run(call, None if method is None else partial(method, self), dto)

    def _joins(self, call: Call, dto: DataTransferObject) -> bool:
        """The class's `may_join`, with the stored state in play."""
        return bool(self._run(call, self.may_join, dto))

    @property
    def state(self) -> StateT:
        """The interaction's state in this call. Change it; the base stores it when the method
        returns, if it changed."""
        return cast(StateT, _in_play(f"{type(self).__name__}.state").state)

    def save(self) -> None:
        """Store the state now, before the method returns: what `continue_with` asks for."""
        call = _in_play("save()")
        if not call.step.writes:
            raise exceptions.ProgrammingError(
                f"{call.step.member} is a read: it stores nothing"
            )
        operations.store(type(self).declaration, type(self)._entries(), call)

    def schedule(self, after: timedelta, dto: InteractionCommand) -> str:
        """Run `dto` — one of the class's writes — on this interaction once `after` has passed, and
        answer the timer's id. Stored with the state when the method returns; the `sweep` fires
        it as the owner, over the latest state, once: its id is the call's `call_id`.

            def hold(self, dto: HoldSeats) -> None:
                self.state.status = "held"
                self.schedule(timedelta(minutes=10), LetSeatsGo())

        A released interaction fires nothing more.
        """
        call = _in_play("schedule()")
        step = type(self).declaration.steps.get(type(dto))
        if step is None or step.kind not in (MethodKind.WRITE, MethodKind.RELEASE):
            raise exceptions.ProgrammingError(
                f"{type(self).__name__} schedules its own writes, not {type(dto).__name__}"
            )
        timer_id = new_entity_id()
        call.timers.append(
            {
                "at": (datetime.now(UTC) + after).isoformat(),
                "member": step.member,
                "values": dto.model_dump(mode="json", exclude={"id", "version", "call_id"}),
                "call_id": timer_id,
            }
        )
        return timer_id

    def continue_with(self, dto: DataTransferObject, return_type: type | None = None) -> Any:
        """Run one more use case on the root bus — a Feature, an ApplicationService, a Pipeline
        — once, with the state already stored: the use case reads what the client sees.

        Twice, or with the state changed and not saved, is a `ProgrammingError`."""
        call = _in_play("continue_with()")
        if call.stored is None or call.changed:
            raise exceptions.ProgrammingError(
                "continue_with runs with the state stored: save() first"
            )
        if call.continued:
            raise exceptions.ProgrammingError("continue_with runs once per operation")
        if self._context_binder is None:
            raise exceptions.ProgrammingError(
                "continue_with needs the bus the interaction is registered on"
            )
        call.continued = True
        return self._context_binder(dto, return_type)

    @classmethod
    def state_of(cls, interaction_id: str) -> StateT | None:
        """The state another use case of the context reads — the owner in play's, none when
        it is not there or expired. To change it, run one of the class's operations."""
        stored = cls._entries().read(interaction_id)
        if stored is None or stored.expired(datetime.now(UTC)):
            return None
        return cast(StateT, cls.declaration.state.model_validate(stored.state))

    @classmethod
    def signal(
        cls,
        bounded_context: "BoundedContext",
        dto: InteractionCommand,
        return_type: type | None = None,
    ) -> Any:
        """Run one of the class's writes on the interaction `dto.id` names, from anywhere: an event
        subscriber, a webhook, a cron — no client, often no owner in play.

            BuyTicket.signal(sales, PaymentConfirmed(id=purchase_id, reference=ref))

        It runs on `bounded_context` as the owner that opened the interaction, over its latest
        state — no version needed —, in the interaction's turn; a `call_id` makes a redelivered
        event run once. An id never opened is `InteractionNotFound`; one open for several owners
        (a named id two tenants share) runs as the owner the context in play names, and is
        refused without one.
        """
        owner = cls._entries(bounded_context).owner_of(dto.id or "")
        if owner is None:
            raise exceptions.InteractionNotFound(f"{cls.__name__} {dto.id} was never opened")
        with ScopedValue(_from_server, True), bounded_context.context(owner):
            return bounded_context(dto, return_type) if return_type else bounded_context(dto)

    @classmethod
    def sweep(
        cls,
        bounded_context: "BoundedContext",
        now: datetime | None = None,
        scope: Sweep = Sweep.EVERY_OWNER,
    ) -> list[str]:
        """Release every expired interaction once, fire the timers that are due, and answer the ids
        released.

            BuyTicket.sweep(sales)                              a cron: every owner
            BuyTicket.sweep(sales, scope=Sweep.OWNER_IN_PLAY)   inside one owner's context

        Each `release` runs on `bounded_context` as a client's would, inside its owner's
        context. A class with no `release` drops the entry, and what was released before is
        dropped past its deadline. `now` is the clock to judge by. Two sweeps at once may both
        call `release`: what it gives back is a Feature's, and a Feature answers a repeat.

        Only what is due is read: each owner's index says when each of its interactions is due
        — a timer, a deadline —, and every owner is every owner that holds one now.
        """
        release = cls.declaration.step_named("release")
        moment = now or datetime.now(UTC)

        def calling(owner: Mapping[str, Any], dto: InteractionCommand) -> None:
            with ScopedValue(_from_server, True), bounded_context.context(owner):
                bounded_context(dto)

        def releasing(owner: Mapping[str, Any], interaction_id: str, version: int) -> None:
            if release is not None:
                release_dto = cast(type[InteractionCommand], release.dto)
                calling(owner, release_dto(id=interaction_id, version=version))

        def firing(
            owner: Mapping[str, Any], interaction_id: str, timer: Mapping[str, Any]
        ) -> None:
            step = cls.declaration.step_named(timer["member"])
            if step is not None:
                dto = step.dto.model_validate(
                    {**timer["values"], "id": interaction_id, "call_id": timer["call_id"]}
                )
                calling(owner, cast(InteractionCommand, dto))

        entries = cls._entries(bounded_context)
        if scope is Sweep.OWNER_IN_PLAY:
            owner = entries.owner_values
            return sweeping.sweep(
                cls.declaration,
                entries,
                partial(releasing, owner),
                partial(firing, owner),
                moment,
            )
        return sweeping.sweep_every_owner(cls.declaration, entries, releasing, firing, moment)

    @classmethod
    def resource_route(cls, dto: type) -> str | None:
        """Where `dto` is served under the resource's base (`@rest.resource("/tickets")`):
        opened at the base, listed there, read by its id, each write an action on it.

            | Operation           | Route                        |
            |---------------------|------------------------------|
            | `start`             | POST   ""                    |
            | `list`              | GET    ""                    |
            | `read`              | GET    /{id}                 |
            | a write (`pick`)    | POST   /{id}/pick            |
            | a read (`quote`)    | GET    /{id}/quote           |
            | `release` (written) | POST   /{id}/release         |
            | `history` (kept)    | GET    /{id}/history         |
            | `heartbeat`         | PUT    /{id}/presence        |
            | `presence`          | GET    /{id}/presence        |
        """
        step = cls.declaration.steps.get(dto)
        if step is None:
            return None
        named = kebab(step.member)
        return {
            MethodKind.START: "POST ",
            MethodKind.LIST: "GET ",
            MethodKind.READ: "GET /{id}" if step.member == "read" else f"GET /{{id}}/{named}",
            MethodKind.WRITE: f"POST /{{id}}/{named}",
            MethodKind.RELEASE: "POST /{id}/release",
            MethodKind.HISTORY: "GET /{id}/history",
            MethodKind.HEARTBEAT: "PUT /{id}/presence",
            MethodKind.PRESENCE: "GET /{id}/presence",
        }[step.kind]

    def start(self, dto: Any) -> Any:
        """Open a new interaction — or join the one `dto.id` names when it is open, open again
        an expired one (`on_expired`). Generated: the base stores the first state once and
        answers `<Class>StartAnswer`. A class writes `start` to fill that first state; what it
        returns is the answer's `result`."""
        return None

    def read(self, dto: Any) -> Any:
        """The state every client sees now: `id`, `version`, `topic`, `state`, `allowed`.
        Generated: the base reads it — a screen reads again when the topic is told a change.
        A class writes `read` to add a `result`."""
        return None

    def heartbeat(self, dto: Any) -> Any:
        """One client is here (`client_id`) and what it is doing (`activity`) — stored apart,
        the version never moves. Generated: the base answers who is present."""
        return None

    def presence(self, dto: Any) -> Any:
        """The clients whose heartbeat still counts (`presence_ttl`). Generated."""
        return None

    def execute(self, dto: DataTransferObject) -> DataTransferObject:
        """Run the operation `dto` names and answer what every client then sees: `id`,
        `version`, `state`, and the method's `result`."""
        declaration = type(self).declaration
        step = declaration.step_of(dto)
        entries = type(self)._entries()
        ran: list[Call] = []

        def perform(call: Call) -> Any:
            ran.append(call)
            return self._perform(call, dto)

        joins = partial(self._joins, dto=dto)
        if step.kind is MethodKind.START:
            answered = operations.start(declaration, entries, step, dto, perform, joins)
            self._told(ran)
            return answered
        if step.kind is MethodKind.HISTORY:
            return operations.history(declaration, entries, step, dto, joins)
        if step.kind is MethodKind.LIST:
            return operations.listing(declaration, entries, step, joins)
        if step.kind is MethodKind.HEARTBEAT:
            return operations.heartbeat(
                declaration, entries, step, cast(HeartbeatCall, dto), joins
            )
        if step.kind is MethodKind.PRESENCE:
            return operations.presence(declaration, entries, step, dto, joins)
        latest = _from_server.get()
        with ScopedValue(_from_server, False):
            answered = operations.operate(
                declaration, entries, step, dto, perform, joins, latest
            )
        self._told(ran)
        return answered

    def list(self, dto: Any) -> Any:
        """The owner's open interactions of this class, the most recently written first — how a
        second device finds what the first one started. Generated. Written last in the class:
        inside its body the name `list` is this method."""
        return None
