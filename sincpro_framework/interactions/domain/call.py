"""One operation while it runs: the state it changes, and what the store holds of it."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sincpro_framework.interactions.domain.method import InteractionMethod
from sincpro_framework.sincpro_abstractions import DataTransferObject


@dataclass
class Call:
    """What one operation holds while it runs. Never an attribute of the shared instance: two
    calls of one interaction run at the same time on the same `Interaction` object."""

    interaction_id: str
    state: DataTransferObject
    version: int
    """The version stored, `0` before `start` stores it."""
    step: InteractionMethod
    stored: dict[str, Any] | None
    """The state as the store holds it, `None` before `start` stores it."""
    released: bool = False
    continued: bool = False
    expires_at: datetime | None = None
    timers: list[dict[str, Any]] = field(default_factory=list)
    """The calls the interaction scheduled to itself and not yet run: `{"at", "member", "values",
    "call_id"}` each, stored with the state."""
    answered: dict[str, Any] = field(default_factory=dict)
    """The result of each `call_id` already run, the most recent last — stored with the state,
    so a retry answers it without running again."""

    @property
    def changed(self) -> bool:
        """Whether the state is no longer what the store holds: a write that changed nothing
        is not stored, and the version another client read stays valid."""
        return self.stored != self.state.model_dump(mode="json")
