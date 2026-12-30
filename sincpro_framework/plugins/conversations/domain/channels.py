"""A channel: where a message goes out to a person beyond the application's own screens — email,
WhatsApp, SMS, a push, a webhook, a language model's prompt. One port, as Novu and Knock name it;
each provider is an adapter the project brings, or installs ready.

    class WhatsAppChannel(Channel):
        name = "whatsapp"

        def send(self, outbound: OutboundMessage) -> Receipt:
            sent = self.client.messages.create(to=outbound.address, body=outbound.body)
            return Receipt(status=DeliveryStatus.SENT, external_id=sent.sid)

What it sends is what any message says (`MessageContent`): a text in a format, files, and cards —
a WhatsApp template is a `TemplateBlock`, a prompt's context a `RecordBlock`.

**Each send is a row.** A notification told through a channel is one `Delivery`: queued when the
notification is written, sent once its write committed, and moved forward by what the provider
answers (`Receipt`) — at once, and later through its webhooks (`RecordDelivery`), found by the
provider's id. Nothing is sent before it is stored, nothing stored is lost to a crash: what stayed
queued is sent again (`ResendDeliveries`). `OutboundMessage.key` is the delivery's id — the
idempotency key a provider that takes one dedupes a retried send by.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import ClassVar

from pydantic import Field

from sincpro_framework.ddd.entity.entity import Entity
from sincpro_framework.ddd.stored_file import StoredFile
from sincpro_framework.plugins.conversations.domain.message import DeliveryStatus
from sincpro_framework.plugins.conversations.messages.blocks import Block
from sincpro_framework.plugins.conversations.messages.content import BodyFormat
from sincpro_framework.sincpro_abstractions import DataTransferObject

PROGRESS = (
    DeliveryStatus.QUEUED,
    DeliveryStatus.SENT,
    DeliveryStatus.DELIVERED,
    DeliveryStatus.READ,
)
"""How far a delivery goes, in order: a receipt never moves it back — a `delivered` that
arrives after a `read` changes nothing."""


class OutboundMessage(DataTransferObject):
    """One message for one person through one channel: who it is for, where it is sent to
    (`address` — an email, a phone number, a device token), and what it says."""

    channel: str
    recipient: str
    """The person, as the application names them — their user id."""
    address: str = ""
    """Where the channel reaches them, as the project resolved it."""
    key: str = ""
    """The delivery's id: the same for every attempt — what a provider dedupes a retry by."""
    subject_type: str = ""
    subject_id: str = ""
    message_id: str = ""
    thread_id: str = ""
    """The thread it was said in — empty for the conversation's main timeline."""
    body: str = ""
    format: BodyFormat = BodyFormat.TEXT
    files: list[StoredFile] = Field(default_factory=list)
    blocks: list[Block] = Field(default_factory=list)


class Receipt(DataTransferObject):
    """What a provider said of one delivery: when it took it (`Channel.send`), and each time it
    tells later — delivered, read, failed."""

    status: DeliveryStatus
    external_id: str = ""
    """The provider's id of what it sent — what its later callbacks name."""
    detail: str = ""
    """Why it failed, as the provider said it."""


@dataclass(kw_only=True)
class Delivery(Entity):
    """One notification through one channel: who it is for and where, how far it went
    (`status`), the provider's id (`external_id`) and how many times it was handed over."""

    notification_id: str = field(
        default="", metadata={"label": {"default": "Notification", "es": "Notificación"}}
    )
    recipient: str = field(
        default="", metadata={"label": {"default": "Recipient", "es": "Destinatario"}}
    )
    channel: str = field(
        default="", metadata={"label": {"default": "Channel", "es": "Canal"}}
    )
    address: str = field(
        default="", metadata={"label": {"default": "Address", "es": "Dirección"}}
    )
    subject_type: str = field(
        default="", metadata={"label": {"default": "About", "es": "Sobre"}}
    )
    subject_id: str = field(
        default="", metadata={"label": {"default": "Record", "es": "Registro"}}
    )
    message_id: str = field(
        default="", metadata={"label": {"default": "Message", "es": "Mensaje"}}
    )
    status: DeliveryStatus = field(
        default=DeliveryStatus.QUEUED,
        metadata={"label": {"default": "Status", "es": "Estado"}},
    )
    external_id: str = field(
        default="", metadata={"label": {"default": "Provider id", "es": "Id del proveedor"}}
    )
    detail: str = field(
        default="", metadata={"label": {"default": "Detail", "es": "Detalle"}}
    )
    attempts: int = field(
        default=0, metadata={"label": {"default": "Attempts", "es": "Intentos"}}
    )

    def sent(self, receipt: Receipt) -> None:
        """What the provider answered to this send — an attempt of our own: its word stands, and
        the id it gave replaces an earlier attempt's, so a later receipt names this send."""
        self.status = receipt.status
        self.detail = receipt.detail
        self.external_id = receipt.external_id or self.external_id

    def received(self, receipt: Receipt) -> bool:
        """What the provider told later of what it sent (a webhook's receipt) — taken only
        forward (`PROGRESS`): a receipt that arrives late never moves it back, a `SENT` never
        brings back one that failed — only a send of our own does (`sent`) —, and a failure is
        taken from anywhere but a message read. Answers whether it changed.

            sent      + Receipt(READ)                 ->  True, read
            read      + Receipt(DELIVERED)            ->  False, it was read already
            failed    + Receipt(SENT)                 ->  False, a late receipt of a failed send
            failed    + Receipt(DELIVERED)            ->  True, it arrived after all
            sent      + Receipt(FAILED, detail=…)     ->  True, failed
        """
        if receipt.status is DeliveryStatus.FAILED:
            moved = self.status not in (DeliveryStatus.READ, DeliveryStatus.FAILED)
        elif self.status is DeliveryStatus.FAILED:
            moved = receipt.status in (DeliveryStatus.DELIVERED, DeliveryStatus.READ)
        else:
            moved = PROGRESS.index(receipt.status) > PROGRESS.index(self.status)
        if moved:
            self.status = receipt.status
            self.detail = receipt.detail
        return moved


class Channel(ABC):
    """One way out. `send` answers what the provider said — a `Receipt`; a channel that raises
    is a `FAILED` delivery, and never fails the deliveries of the others."""

    name: ClassVar[str] = ""

    @abstractmethod
    def send(self, outbound: OutboundMessage) -> Receipt:
        """Hand `outbound` to the provider."""
