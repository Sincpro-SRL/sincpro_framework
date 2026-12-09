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
from typing import ClassVar, Generic, TypeVar

from sincpro_framework.sincpro_abstractions import DataTransferObject, ReadOnly

OWNER_MARK = 16
"""How many hexadecimal digits of its owner's digest an interaction's topic carries."""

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
    """The generated `read`: the state every client sees now — read again when the topic its
    answer names is told a change (`ChangeNotice`)."""

    interaction: ClassVar[str] = ""
    """The class it reads, as its topic names it (`BuyTicket`) — set when the class is
    declared."""

    @classmethod
    def notice_topic(cls, bounded_context: str, key: str) -> str:
        """The topic `key` ends — its owner's mark and its id: what its writes notify, and what
        a stream opened on this read listens to."""
        return f"interaction:{bounded_context}.{cls.interaction}:{key}"

    @classmethod
    def notice_payload(cls, key: str) -> dict[str, str]:
        """The read that opens the topic `key` ends: its id, past the owner's mark. The read
        answers the caller's own topic, so a mark not theirs is not found."""
        return {"id": key[OWNER_MARK + 1 :]}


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
    topic: str = ""
    """What its changes are told on (`interaction:sales.BuyTicket:<owner mark>:<id>`): a client streaming it
    reads again when the version it holds is no longer the topic's position."""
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
