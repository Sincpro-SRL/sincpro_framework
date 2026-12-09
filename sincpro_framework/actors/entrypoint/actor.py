"""`Actor`: one class a client drives, its state in the context store, its methods on the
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

from sincpro_framework.actors.adapters.entries import ActorEntries
from sincpro_framework.actors.domain import exceptions
from sincpro_framework.actors.domain.call import Call
from sincpro_framework.actors.domain.calls import (
    ActorCommand,
    ActorQuery,
    HeartbeatCall,
    StateT,
)
from sincpro_framework.actors.domain.declaration import (
    ActorDeclaration,
    Concurrency,
    OnExpired,
    Sweep,
    Turns,
    declaration_of,
)
from sincpro_framework.actors.domain.method import MethodKind
from sincpro_framework.actors.services import operations, sweeping
from sincpro_framework.common.ids import new_entity_id
from sincpro_framework.context import ContextKey, ContextStore, Owner, use_context
from sincpro_framework.sincpro_abstractions import ApplicationService, DataTransferObject

if TYPE_CHECKING:
    from sincpro_framework.use_bus import UseFramework

_running: ContextVar[Call | None] = ContextVar("sincpro_actor_call", default=None)

_from_server: ContextVar[bool] = ContextVar("sincpro_actor_from_server", default=False)
"""Whether the call in progress came from the server — `signal`, a timer, the sweep —, which
writes over the latest state without a version a client read."""


def _in_play(name: str) -> Call:
    """The call running now. Outside one of the class's operations there is none."""
    call = _running.get()
    if call is None:
        raise exceptions.ProgrammingError(f"{name} is there only while an operation runs")
    return call


class Actor(ApplicationService, Generic[StateT]):
    """One place for a process several calls build: its state, and every operation on it.

        @sales.actor
        class BuyTicket(Actor[PurchaseState]):
            def validate(self, dto: ValidatePurchase) -> Quote:
                quote = self.feature_bus(CommandQuote(seats=dto.seats), Quote)
                self.state.seats, self.state.total = dto.seats, quote.total
                return quote

    Each public method is an operation, `sales.ValidatePurchase` on the bus and
    `buyTicketActor.validate` on a generated client. `self.state` is the shared state:
    change it, and the base stores it when the method returns. `start`, `read`, `heartbeat`,
    `presence` and `list` are generated when the class does not write them (`BuyTicket.Start`,
    …). A `start` that names an id opens it, or joins it when it is already open.

    What the class body may declare:

    - `owned_by` — whose an actor is, by the keys of the call's context. The default is
      one user within a tenant: their phone and their desktop share it. `Owner.BY_TENANT` is
      everybody's in the tenant; `()` everybody's.
    - `concurrency` — `Concurrency.VERSIONED` (a write sends the version it read) or
      `Concurrency.LATEST` (it may leave it out).
    - `transitions` — `{status: {method, …}}`, the writes allowed from each `state.status`.
      Without it every write runs in any order. A read, `release` and presence are never gated.
    - `expires` — past it, only `release` sees the actor, and `sweep` calls it.
    - `presence_ttl`, `activities` — how long a heartbeat counts, and the tokens its
      `activity` may be.
    - `turns` — `Turns.ONE_AT_A_TIME` (each write waits for the one running, up to
      `turn_timeout`) or `Turns.CONCURRENT`.
    - `on_expired` — what a `start` naming an expired id does: `OnExpired.RESTART` or `REFUSE`.

    Beyond a client's calls: `schedule(after, dto)` inside a write runs `dto` on the actor
    later, fired by `sweep`; `signal(bus, dto)` runs a write from anywhere that knows the id —
    an event subscriber, a webhook — as the actor's owner, over its latest state.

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
    bounded_context: ClassVar[str | None] = None
    """The bounded context the class is registered on — `@bus.actor` says it."""
    declaration: ClassVar[ActorDeclaration]
    """What the class declares: its state, its operations and the settings above."""
    Start: ClassVar[type[ActorCommand]]
    Read: ClassVar[type[ActorQuery]]
    Heartbeat: ClassVar[type[HeartbeatCall]]
    Presence: ClassVar[type[ActorQuery]]
    List: ClassVar[type[DataTransferObject]]

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Read what the class declares (`declaration_of`) and publish the DTOs of the
        operations the base answers for it. A base still generic declares nothing."""
        super().__init_subclass__(**kwargs)
        declaration = declaration_of(cls, Actor)
        if declaration is None:
            return
        cls.declaration = declaration
        for step in declaration.steps.values():
            if step.method is None:
                setattr(cls, step.member.title(), step.dto)

    @classmethod
    def _entries(cls, store: ContextStore | None = None) -> ActorEntries:
        """The actors of this class for the owner in play, in `store` — else the one the
        context uses. Named by the bounded context too, so `sales.Checkout` and
        `billing.Checkout` never share an entry."""
        if not cls.bounded_context:
            raise exceptions.ProgrammingError(
                f"{cls.__name__} is not registered on a bus: @bus.actor"
            )
        context = use_context()
        return ActorEntries(
            store or context.store_in_use(),
            context,
            cls.declaration.owned_by,
            f"{cls.bounded_context}.{cls.__name__}",
        )

    def may_join(self, dto: DataTransferObject) -> bool:
        """Whether this caller takes part in the actor it named — `self.state` is the
        stored one. Everybody its owner lets in, unless the project says otherwise:

            def may_join(self, dto) -> bool:
                return self.context.get(ContextKey.USER_ID) in self.state.guests
        """
        return True

    def _run(self, call: Call, function: Any, dto: DataTransferObject) -> Any:
        """Run `function(dto)` with `call` in play, so `self.state` is the call's. The
        execution's context names the actor, for a log or a span."""
        token = _running.set(call)
        try:
            self.context[ContextKey.ACTOR_CONTEXT] = {
                "actor": type(self).__name__,
                "id": call.actor_id,
            }
            return None if function is None else function(dto)
        finally:
            _running.reset(token)

    def _perform(self, call: Call, dto: DataTransferObject) -> Any:
        """Run the method the call's operation names, when the class wrote one."""
        method = call.step.method
        return self._run(call, None if method is None else partial(method, self), dto)

    def _joins(self, call: Call, dto: DataTransferObject) -> bool:
        """The class's `may_join`, with the stored state in play."""
        return bool(self._run(call, self.may_join, dto))

    @property
    def state(self) -> StateT:
        """The actor's state in this call. Change it; the base stores it when the method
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

    def schedule(self, after: timedelta, dto: ActorCommand) -> str:
        """Run `dto` — one of the class's writes — on this actor once `after` has passed, and
        answer the timer's id. Stored with the state when the method returns; the `sweep` fires
        it as the owner, over the latest state, once: its id is the call's `call_id`.

            def hold(self, dto: HoldSeats) -> None:
                self.state.status = "held"
                self.schedule(timedelta(minutes=10), LetSeatsGo())

        A released actor fires nothing more.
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
                "continue_with needs the bus the actor is registered on"
            )
        call.continued = True
        return self._context_binder(dto, return_type)

    @classmethod
    def state_of(cls, actor_id: str) -> StateT | None:
        """The state another use case of the context reads — the owner in play's, none when
        it is not there or expired. To change it, run one of the class's operations."""
        stored = cls._entries().read(actor_id)
        if stored is None or stored.expired(datetime.now(UTC)):
            return None
        return cast(StateT, cls.declaration.state.model_validate(stored.state))

    @classmethod
    def signal(
        cls, bus: "UseFramework", dto: ActorCommand, return_type: type | None = None
    ) -> Any:
        """Run one of the class's writes on the actor `dto.id` names, from anywhere: an event
        subscriber, a webhook, a cron — no client, often no owner in play.

            BuyTicket.signal(sales, PaymentConfirmed(id=purchase_id, reference=ref))

        It runs on `bus` as the owner that opened the actor, over its latest state — no
        version needed —, in the actor's turn; a `call_id` makes a redelivered event run once.
        An id never opened is `ActorNotFound`.
        """
        owner = cls._entries(bus.store()).owner_of(dto.id or "")
        if owner is None:
            raise exceptions.ActorNotFound(f"{cls.__name__} {dto.id} was never opened")
        token = _from_server.set(True)
        try:
            with bus.context(owner):
                return bus(dto, return_type) if return_type else bus(dto)
        finally:
            _from_server.reset(token)

    @classmethod
    def sweep(
        cls,
        bus: "UseFramework",
        now: datetime | None = None,
        scope: Sweep = Sweep.EVERY_OWNER,
    ) -> list[str]:
        """Release every expired actor once, fire the timers that are due, and answer the ids
        released.

            BuyTicket.sweep(sales)                              a cron: every owner
            BuyTicket.sweep(sales, scope=Sweep.OWNER_IN_PLAY)   inside one owner's context

        Each `release` runs on `bus` as a client's would, inside its owner's context. A class
        with no `release` drops the entry, and what was released before is dropped past its
        deadline. `now` is the clock to judge by. Two sweeps at once may both call `release`:
        what it gives back is a Feature's, and a Feature answers a repeat.

        Every owner is every owner that started one since the owners index exists; a sweep of
        `Sweep.OWNER_IN_PLAY` adds the owner in play to it, so a per-owner cron that ran before
        brings its owners in.
        """
        release = cls.declaration.step_named("release")
        moment = now or datetime.now(UTC)

        def calling(owner: Mapping[str, Any], dto: ActorCommand) -> None:
            token = _from_server.set(True)
            try:
                with bus.context(owner):
                    bus(dto)
            finally:
                _from_server.reset(token)

        def releasing(owner: Mapping[str, Any], actor_id: str, version: int) -> None:
            if release is not None:
                release_dto = cast(type[ActorCommand], release.dto)
                calling(owner, release_dto(id=actor_id, version=version))

        def firing(owner: Mapping[str, Any], actor_id: str, timer: Mapping[str, Any]) -> None:
            step = cls.declaration.step_named(timer["member"])
            if step is not None:
                dto = step.dto.model_validate(
                    {**timer["values"], "id": actor_id, "call_id": timer["call_id"]}
                )
                calling(owner, cast(ActorCommand, dto))

        entries = cls._entries(bus.store())
        if scope is Sweep.OWNER_IN_PLAY:
            entries.register_owner()
            owner = entries.owner_values
            return sweeping.sweep(
                cls.declaration,
                entries,
                partial(releasing, owner),
                partial(firing, owner),
                moment,
            )
        return sweeping.sweep_every_owner(cls.declaration, entries, releasing, firing, moment)

    def execute(self, dto: DataTransferObject) -> DataTransferObject:
        """Run the operation `dto` names and answer what every client then sees: `id`,
        `version`, `state`, and the method's `result`."""
        declaration = type(self).declaration
        step = declaration.step_of(dto)
        entries = type(self)._entries()
        perform = partial(self._perform, dto=dto)
        joins = partial(self._joins, dto=dto)
        if step.kind is MethodKind.START:
            return operations.start(declaration, entries, step, dto, perform, joins)
        if step.kind is MethodKind.LIST:
            return operations.listing(declaration, entries, step, joins)
        if step.kind is MethodKind.HEARTBEAT:
            return operations.heartbeat(
                declaration, entries, step, cast(HeartbeatCall, dto), joins
            )
        if step.kind is MethodKind.PRESENCE:
            return operations.presence(declaration, entries, step, dto, joins)
        latest = _from_server.get()
        token = _from_server.set(False)
        try:
            return operations.operate(declaration, entries, step, dto, perform, joins, latest)
        finally:
            _from_server.reset(token)
