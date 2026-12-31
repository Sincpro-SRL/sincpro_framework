"""Interactions: one place for a process several calls build — its state, shared by every client of
its owner, and every operation on it — instead of N use cases that each read and write a piece
of it. As in Orleans, Dapr and Durable Entities: one write at a time per interaction, timers, and a
write from anywhere that knows its id (`signal`).

    from sincpro_framework.interactions import Interaction, InteractionCommand

    @sales.interaction
    class BuyTicket(Interaction[PurchaseState]):
        transitions = {"new": {"validate"}, "quoted": {"validate", "hold"}}

        @sales.interaction.operation
        def validate(self, dto: ValidatePurchase) -> Quote:
            quote = self.feature_bus(CommandQuote(seats=dto.seats), Quote)
            self.state.seats, self.state.total, self.state.status = dto.seats, quote.total, "quoted"
            return quote

    opened = sales(BuyTicket.Start())
    sales(ValidatePurchase(id=opened.id, version=opened.version, seats=["a1"]))

    domain/        calls.py        what a client sends, and the answer every operation gives
                   declaration.py  what a class declares, read when Python reads the class
                   method.py       one method of an interaction and its kind
                   call.py         one operation while it runs
                   events.py       what a stored write tells: `InteractionEvent`
                   exceptions.py   what an interaction refuses
    adapters/      entries.py      the interactions of one owner in the context store
    services/      operations.py   start, operate, heartbeat, presence — each write in its turn
                   sweeping.py     release what expired and fire the timers due — of one owner,
                                   or of every owner
    entrypoint/    interaction.py        `Interaction`, the class a project writes
                   problems.py           `find_interaction_problems`: what a declaration leaves that will hurt
                                         (the sweep cron: `entrypoints.adapters.cron.interaction_sweeps`)
    mixins/        bus_interactions.py   `@billing.interaction`
"""

from typing import TYPE_CHECKING, Any

from sincpro_framework.interactions.domain.calls import (
    ClientPresent,
    HeartbeatCall,
    InteractionAnswer,
    InteractionCommand,
    InteractionListing,
    InteractionQuery,
    InteractionRead,
    InteractionWrite,
    OpenInteraction,
)
from sincpro_framework.interactions.domain.declaration import (
    Concurrency,
    InteractionDeclaration,
    OnExpired,
    Sweep,
    Turns,
)
from sincpro_framework.interactions.domain.exceptions import (
    InteractionBusy,
    InteractionNotFound,
    InteractionRefused,
    TransitionNotAllowed,
)
from sincpro_framework.interactions.domain.method import InteractionMethod, MethodKind
from sincpro_framework.interactions.entrypoint.interaction import Interaction
from sincpro_framework.interactions.entrypoint.problems import find_interaction_problems

if TYPE_CHECKING:
    from sincpro_framework.interactions.domain.events import (
        InteractionChange,
        InteractionEvent,
    )


def __getattr__(name: str) -> Any:
    """`InteractionChange` and `InteractionEvent`, imported at the first who asks for them —
    every bus loads this package, and a process that never reads an interaction's events never
    loads them nor the DDD layer under them."""
    if name in ("InteractionChange", "InteractionEvent"):
        from sincpro_framework.interactions.domain import events

        return getattr(events, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ClientPresent",
    "Concurrency",
    "find_interaction_problems",
    "HeartbeatCall",
    "Interaction",
    "InteractionAnswer",
    "InteractionBusy",
    "InteractionChange",
    "InteractionCommand",
    "InteractionDeclaration",
    "InteractionEvent",
    "InteractionListing",
    "InteractionMethod",
    "InteractionNotFound",
    "InteractionQuery",
    "InteractionRead",
    "InteractionRefused",
    "InteractionWrite",
    "MethodKind",
    "OnExpired",
    "OpenInteraction",
    "Sweep",
    "TransitionNotAllowed",
    "Turns",
]
