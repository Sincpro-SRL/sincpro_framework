"""What a client sends an interaction, and what every operation answers.

InteractionCommand  a write: the id start answered, the version the client read, its call_id
InteractionQuery    a read: the id; a wire publishes it as a read
HeartbeatCall       the generated `heartbeat`: which client is here, and what it is doing
InteractionAnswer   id, version, the state after the call, the method's own result, and what a
                    client may call next
ClientPresent       one client `presence` answers
InteractionWrite    one write `history` answers
"""

from datetime import datetime
from typing import Any, Generic, TypeVar

from sincpro_framework.sincpro_abstractions import DataTransferObject, ReadOnly

StateT = TypeVar("StateT", bound=DataTransferObject)
ResultT = TypeVar("ResultT")


class InteractionCommand(DataTransferObject):
    """A call that may write the interaction. `id` is absent only on `start`.

    `version` is the one the client read. With `Concurrency.VERSIONED` a write without it is
    refused; with `Concurrency.LATEST` it may be left out. Either way, a version that is no
    longer the stored one loses with `EntryConflict`.
    """

    id: str | None = None
    version: int | None = None
    call_id: str | None = None
    """The caller's key for this call: sent again — a retry after a timeout, a double click —
    it runs once, and answers what it answered the first time (`Idempotency-Key`)."""


class InteractionQuery(ReadOnly):
    """A call that only reads the interaction — `read`, `presence`, or a method of the class
    whose DTO extends it."""

    id: str | None = None


class InteractionRead(InteractionQuery):
    """The generated `read`: the state every client sees now. Watched on the REST wire
    (`GET …-read/changes?id=…`): one event per version stored, the first one the state as it
    is when the watch opens."""

    @classmethod
    def watch_from(cls, payload: dict[str, Any], last_event_id: str | None) -> dict[str, Any]:
        """The same read: a version the client already has is not told again."""
        return payload

    @classmethod
    def watched(
        cls, payload: dict[str, Any], answer: dict[str, Any]
    ) -> tuple[list[tuple[str, Any]], dict[str, Any]]:
        """The answer as one event, its version the event's id."""
        return [(str(answer["version"]), answer)], payload


class HeartbeatCall(InteractionCommand):
    """The generated `heartbeat`: which client is here, and a short token of what it is doing.
    It never moves the version."""

    client_id: str
    activity: str = ""


class InteractionAnswer(DataTransferObject, Generic[StateT, ResultT]):
    """What every operation of an interaction answers: the state every client shares after the
    call, and what the method itself returned.

    Each operation answers its own subclass, named by the class and the method
    (`BuyTicketValidateAnswer` is an `InteractionAnswer[PurchaseState, Quote]`), so a generated
    client has a type per method.
    """

    id: str
    version: int
    state: StateT
    result: ResultT | None = None
    released: bool = False
    """Whether `release` ran: the interaction is read from now on, never written."""
    expires_at: datetime | None = None
    """When the sweep releases it, moved by every write — none for one that never expires."""
    allowed: list[str] = []
    """The writes a client may call now, by method name: what a screen enables."""


class OpenInteraction(DataTransferObject, Generic[StateT]):
    """One open interaction of the owner: what a client needs to join it."""

    id: str
    version: int
    state: StateT
    expires_at: datetime | None = None


class InteractionListing(DataTransferObject, Generic[StateT]):
    """The owner's open interactions of one class — not expired, not released —, the most
    recently written first: how a second device finds what the first one started."""

    items: list[OpenInteraction[StateT]]


class InteractionWrite(DataTransferObject):
    """One stored write, as the generated `history` answers it: the version it left, the
    method, what it did, who did it, when, and the top-level fields of the state it changed.
    """

    version: int
    member: str
    change: str
    actor: str | None = None
    at: datetime
    fields: list[str] = []


class ClientPresent(DataTransferObject):
    """One client still beating: whose it is, what it last said, and when."""

    client_id: str
    user: str
    activity: str
    at: datetime
