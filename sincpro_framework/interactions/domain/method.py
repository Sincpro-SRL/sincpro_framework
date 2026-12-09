"""One operation of an interaction: the method a DTO runs, and what kind of call it is."""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sincpro_framework.sincpro_abstractions import DataTransferObject


class MethodKind(StrEnum):
    """What a call does to the stored interaction."""

    START = "start"
    """Opens a new one. The class may write `start` to fill the first state."""
    WRITE = "write"
    """Changes the state. The only kind `transitions` gates."""
    RELEASE = "release"
    """Gives back what the interaction holds. Runs from every status, and after it expired."""
    READ = "read"
    """Reads the state. Never stored."""
    HEARTBEAT = "heartbeat"
    """Says a client is here. Stored apart, never moves the version."""
    PRESENCE = "presence"
    """Who is still here."""
    LIST = "list"
    """The owner's open interactions of the class."""
    HISTORY = "history"
    """Who wrote what and when — generated when the class keeps a `history`."""


@dataclass(frozen=True)
class InteractionMethod:
    """One operation: the class's method (`None` when the base answers it), the DTO it takes,
    and the answer the contract publishes for it."""

    member: str
    kind: MethodKind
    dto: type[DataTransferObject]
    method: Callable[..., Any] | None
    answer: type[DataTransferObject]
    """An `InteractionAnswer` — an `InteractionListing` for the generated `list`."""

    @property
    def writes(self) -> bool:
        """Whether the call carries the version it read and may store the state."""
        return self.kind in (MethodKind.START, MethodKind.WRITE, MethodKind.RELEASE)
