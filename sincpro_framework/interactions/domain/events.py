"""What happened to an interaction, told outside it: one event class, its `change` says what.

    InteractionEvent(change=STARTED,  entity_type="sales.BuyTicket", entity_id=id, version=1)
    InteractionEvent(change=CHANGED,  ..., member="validate", fields=["seats", "total"])
    InteractionEvent(change=SIGNALED, ..., member="mark_paid")       a signal, a timer: the server
    InteractionEvent(change=RELEASED, ..., member="release")

Without the state: whoever wants it reads the interaction as its owner, through `may_join`.
"""

from dataclasses import dataclass, field
from enum import StrEnum

from sincpro_framework.ddd import DomainEvent


class InteractionChange(StrEnum):
    """What a stored write did to an interaction."""

    STARTED = "started"
    """Opened: its first state stored."""
    CHANGED = "changed"
    """A client's write changed its state."""
    SIGNALED = "signaled"
    """A write the server made — `signal`, a timer — changed its state."""
    RELEASED = "released"
    """`release` ran: it is read from now on, never written."""


@dataclass(kw_only=True)
class InteractionEvent(DomainEvent):
    """One stored write of an interaction: which class (`entity_type`, `sales.BuyTicket`) and
    id (`entity_id`), the version it left, the method that ran, the top-level fields of the
    state it changed, and who did it (`actor`)."""

    name = "sincpro.interactions.interaction"

    label: dict[str, str] = field(
        default_factory=lambda: {"default": "Interaction", "es": "Interacción"},
        metadata={"label": {"default": "What happened", "es": "Qué pasó"}},
    )
    change: InteractionChange = field(
        default=InteractionChange.CHANGED,
        metadata={"label": {"default": "Change", "es": "Cambio"}},
    )
    version: int = field(
        default=0, metadata={"label": {"default": "Version", "es": "Versión"}}
    )
    member: str = field(default="", metadata={"label": {"default": "Method", "es": "Método"}})
    fields: list[str] = field(
        default_factory=list,
        metadata={"label": {"default": "Fields changed", "es": "Campos cambiados"}},
    )
