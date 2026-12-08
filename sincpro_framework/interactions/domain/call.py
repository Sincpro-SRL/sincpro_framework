"""One operation while it runs: the state it changes, and what the store holds of it."""

from dataclasses import dataclass
from typing import Any

from sincpro_framework.interactions.domain.step import Step
from sincpro_framework.sincpro_abstractions import DataTransferObject


@dataclass
class Call:
    """What one operation holds while it runs. Never an attribute of the shared instance: two
    calls of one interaction run at the same time on the same `Interaction` object."""

    interaction_id: str
    state: DataTransferObject
    version: int
    """The version stored, `0` before `start` stores it."""
    step: Step
    stored: dict[str, Any] | None
    """The state as the store holds it, `None` before `start` stores it."""
    released: bool = False
    continued: bool = False

    @property
    def changed(self) -> bool:
        """Whether the state is no longer what the store holds: a write that changed nothing
        is not stored, and the version another client read stays valid."""
        return self.stored != self.state.model_dump(mode="json")
