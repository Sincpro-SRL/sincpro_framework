"""What a test reads of a service beside its executions: an event its database stored, a message its
broker carried."""

from datetime import datetime
from typing import Any

from sincpro_framework.event_driven import Envelope
from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject


class StoredEvent(ImmutableDataTransferObject):
    """A domain event as a service's database stored it — read straight from its event
    table."""

    database: str
    """The name the test environment gave the database it was read from."""
    table: str
    id: str
    name: str
    entity_type: str
    entity_id: str
    correlation_id: str | None
    causation_id: str | None
    actor: str | None = None
    created_at: datetime
    payload: dict[str, Any]


class HeardMessage(ImmutableDataTransferObject):
    """A message a `BrokerListener` heard on a channel, with the envelope it travelled in."""

    channel: str
    envelope: Envelope
    body: Any
    """The message as JSON, read back; its bytes when they are not JSON."""
