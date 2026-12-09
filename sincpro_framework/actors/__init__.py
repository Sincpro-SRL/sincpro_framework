"""Actors: one place for a process several calls build — its state, shared by every client of
its owner, and every operation on it — instead of N use cases that each read and write a piece
of it. As in Orleans, Dapr and Durable Entities: one write at a time per actor, timers, and a
write from anywhere that knows its id (`signal`).

    from sincpro_framework.actors import Actor, ActorCommand

    @sales.actor
    class BuyTicket(Actor[PurchaseState]):
        transitions = {"new": {"validate"}, "quoted": {"validate", "hold"}}

        def validate(self, dto: ValidatePurchase) -> Quote:
            quote = self.feature_bus(CommandQuote(seats=dto.seats), Quote)
            self.state.seats, self.state.total, self.state.status = dto.seats, quote.total, "quoted"
            return quote

    opened = sales(BuyTicket.Start())
    sales(ValidatePurchase(id=opened.id, version=opened.version, seats=["a1"]))

    domain/        calls.py        what a client sends, and the answer every operation gives
                   declaration.py  what a class declares, read when Python reads the class
                   method.py       one method of an actor and its kind
                   call.py         one operation while it runs
                   exceptions.py   what an actor refuses
    adapters/      entries.py      the actors of one owner in the context store
    services/      operations.py   start, operate, heartbeat, presence — each write in its turn
                   sweeping.py     release what expired and fire the timers due — of one owner,
                                   or of every owner
    entrypoint/    actor.py        `Actor`, the class a project writes
    mixins/        bus_actors.py   `@bus.actor`
"""

from sincpro_framework.actors.domain.calls import (
    ActiveActor,
    ActorAnswer,
    ActorCommand,
    ActorListing,
    ActorQuery,
    ClientPresent,
    HeartbeatCall,
)
from sincpro_framework.actors.domain.declaration import (
    ActorDeclaration,
    Concurrency,
    OnExpired,
    Sweep,
    Turns,
)
from sincpro_framework.actors.domain.exceptions import (
    ActorBusy,
    ActorNotFound,
    ActorRefused,
    TransitionNotAllowed,
)
from sincpro_framework.actors.domain.method import ActorMethod, MethodKind
from sincpro_framework.actors.entrypoint.actor import Actor

__all__ = [
    "ClientPresent",
    "Concurrency",
    "HeartbeatCall",
    "Actor",
    "ActorAnswer",
    "ActorBusy",
    "ActorCommand",
    "ActorDeclaration",
    "ActorListing",
    "ActorNotFound",
    "ActorQuery",
    "ActorRefused",
    "ActiveActor",
    "ActorMethod",
    "MethodKind",
    "TransitionNotAllowed",
    "OnExpired",
    "Sweep",
    "Turns",
]
