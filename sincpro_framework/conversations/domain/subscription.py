"""Who follows a conversation, what each of them is told, and how far each one read.

    Subscription   a person follows a record's conversation, and why (`SubscriptionReason`)
    Notification   one person told one thing — what changed, why they are told, and how each
                   channel delivered it
    ReadMarker     the last message a person read of a record's conversation (Slack's
                   `last_read`): what an unread count is counted from

All three are entities the project maps like `Message` — one table for the whole application, or
a subclass per context. They are written by subscribers of the messages' events
(`MessageNotifications`), never inside the write of the message: posting is never slower nor
refused because somebody is to be told.
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from sincpro_framework.conversations.domain.channels import Delivery
from sincpro_framework.conversations.domain.message import MessageChange
from sincpro_framework.ddd.entity.entity import Entity


class SubscriptionReason(StrEnum):
    """Why a person follows a conversation — what a notification says it was sent for, as
    GitHub's `reason` does."""

    AUTHOR = "author"
    """They wrote in it."""
    MENTIONED = "mentioned"
    ASSIGNED = "assigned"
    """The project's own reason to follow a record — its owner, its assignee."""
    MANUAL = "manual"
    """They chose to follow it."""


@dataclass(kw_only=True)
class Subscription(Entity):
    """`subscriber` follows the conversation of the record `subject_type`/`subject_id`. A muted
    one stays — so posting again does not follow it again — and is told nothing."""

    subject_type: str = field(
        default="", metadata={"label": {"default": "About", "es": "Sobre"}}
    )
    subject_id: str = field(
        default="", metadata={"label": {"default": "Record", "es": "Registro"}}
    )
    subscriber: str = field(
        default="", metadata={"label": {"default": "Subscriber", "es": "Suscriptor"}}
    )
    reason: SubscriptionReason = field(
        default=SubscriptionReason.MANUAL,
        metadata={"label": {"default": "Reason", "es": "Motivo"}},
    )
    muted: bool = field(
        default=False, metadata={"label": {"default": "Muted", "es": "Silenciado"}}
    )


@dataclass(kw_only=True)
class Notification(Entity):
    """`recipient` told that a message of a record changed (`change`), by `actor`, because of
    `reason` — read when `read_at` is set; `deliveries` is what each channel answered. `event_id`
    is the message event that told it: one notification per recipient and event."""

    recipient: str = field(
        default="", metadata={"label": {"default": "Recipient", "es": "Destinatario"}}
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
    event_id: str = field(
        default="", metadata={"label": {"default": "Event", "es": "Evento"}}
    )
    change: MessageChange = field(
        default=MessageChange.POSTED,
        metadata={"label": {"default": "Change", "es": "Cambio"}},
    )
    reason: SubscriptionReason = field(
        default=SubscriptionReason.MANUAL,
        metadata={"label": {"default": "Reason", "es": "Motivo"}},
    )
    actor: str = field(default="", metadata={"label": {"default": "By", "es": "Por"}})
    excerpt: str = field(
        default="", metadata={"label": {"default": "Excerpt", "es": "Extracto"}}
    )
    read_at: datetime | None = field(
        default=None, metadata={"label": {"default": "Read", "es": "Leído"}}
    )
    deliveries: list[Delivery] = field(
        default_factory=list, metadata={"label": {"default": "Deliveries", "es": "Entregas"}}
    )


@dataclass(kw_only=True)
class ReadMarker(Entity):
    """The last message `reader` read of the record's conversation."""

    subject_type: str = field(
        default="", metadata={"label": {"default": "About", "es": "Sobre"}}
    )
    subject_id: str = field(
        default="", metadata={"label": {"default": "Record", "es": "Registro"}}
    )
    reader: str = field(default="", metadata={"label": {"default": "Reader", "es": "Lector"}})
    last_read: str = field(
        default="", metadata={"label": {"default": "Last read", "es": "Último leído"}}
    )
