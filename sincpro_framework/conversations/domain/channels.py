"""A channel: where a message goes out to a person beyond the application's own screens — email,
WhatsApp, SMS, a push, a webhook, a language model's prompt. One port, as Novu and Knock name it;
each provider is an adapter the project brings, or installs ready.

    class WhatsAppChannel(Channel):
        name = "whatsapp"

        def send(self, outbound: OutboundMessage) -> Delivery:
            sent = self.client.messages.create(to=outbound.address, body=outbound.body)
            return Delivery(channel=self.name, external_id=sent.sid, status=DeliveryStatus.SENT)

What it sends is what any message says (`MessageContent`): a text in a format, files, and cards —
a WhatsApp template is a `TemplateBlock`, a prompt's context a `RecordBlock`. What a provider
answers later — delivered, read, failed — comes back as `Message.delivered(status)`, one more
event of the message.
"""

from abc import ABC, abstractmethod
from typing import ClassVar

from pydantic import Field

from sincpro_framework.conversations.domain.message import DeliveryStatus
from sincpro_framework.ddd.stored_file import StoredFile
from sincpro_framework.messages.blocks import Block
from sincpro_framework.messages.content import BodyFormat
from sincpro_framework.sincpro_abstractions import DataTransferObject


class OutboundMessage(DataTransferObject):
    """One message for one person through one channel: who it is for, where it is sent to
    (`address` — an email, a phone number, a device token), and what it says."""

    channel: str
    recipient: str
    """The person, as the application names them — their user id."""
    address: str = ""
    """Where the channel reaches them, as the project resolved it."""
    subject_type: str = ""
    subject_id: str = ""
    message_id: str = ""
    body: str = ""
    format: BodyFormat = BodyFormat.TEXT
    files: list[StoredFile] = Field(default_factory=list)
    blocks: list[Block] = Field(default_factory=list)


class Delivery(DataTransferObject):
    """What a channel answered for one outbound message."""

    channel: str
    status: DeliveryStatus
    external_id: str = ""
    """The provider's id of what it sent — what its later callbacks name."""
    detail: str = ""
    """Why it failed, as the provider said it."""


class Channel(ABC):
    """One way out. `send` answers what the provider said, or a `Delivery` with
    `DeliveryStatus.FAILED` — a channel that is down never fails the notification of the
    others."""

    name: ClassVar[str] = ""

    @abstractmethod
    def send(self, outbound: OutboundMessage) -> Delivery:
        """Hand `outbound` to the provider."""
