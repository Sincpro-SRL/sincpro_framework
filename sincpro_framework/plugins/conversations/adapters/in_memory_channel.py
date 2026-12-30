"""`InMemoryChannel`: a channel that keeps what it sends — for tests, a demo, or a screen that
shows what would go out before a provider is wired."""

from typing import ClassVar

from sincpro_framework.common.ids import new_entity_id
from sincpro_framework.plugins.conversations.domain.channels import (
    Channel,
    OutboundMessage,
    Receipt,
)
from sincpro_framework.plugins.conversations.domain.message import DeliveryStatus


class InMemoryChannel(Channel):
    """Every outbound message, in `sent`, answered `SENT` with an id of its own."""

    name: ClassVar[str] = "in_memory"

    def __init__(self, name: str = "in_memory") -> None:
        """`name` is the channel it stands for — `email`, `whatsapp` —, so a test reads what
        would have gone out through each."""
        self.name = name  # type: ignore[misc]
        self.sent: list[OutboundMessage] = []

    def send(self, outbound: OutboundMessage) -> Receipt:
        """Kept in `sent`; answered `SENT` with an id of its own."""
        self.sent.append(outbound)
        return Receipt(status=DeliveryStatus.SENT, external_id=new_entity_id())
