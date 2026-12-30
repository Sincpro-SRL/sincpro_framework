"""Who follows a conversation, what each of them is told, and how far each one read.

    Subscription   a person follows a conversation — a record's, or a chat they are a member
                   of —, why (`SubscriptionReason`) and how much they are told
                   (`NotificationLevel`)
    Notification   one person told one thing — what changed and why they are told; each
                   channel it went out through is a `Delivery` of its own
    ReadMarker     the last message a person read of a conversation (Slack's `last_read`): what
                   "unread" is judged from

All three are entities the project maps like `Message` — one table for the whole application, or
a subclass per context. They are written by subscribers of the messages' events
(`ConversationEvents`), never inside the write of the message: posting is never slower nor
refused because somebody is to be told.
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from sincpro_framework.ddd.entity.entity import Entity
from sincpro_framework.plugins.conversations.domain.message import MessageChange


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
    MEMBER = "member"
    """They are a member of the chat — a direct message, a group, a channel."""
    LEFT = "left"
    """They were a member of the chat and left it: told nothing, listed nowhere; joining again
    makes them a member."""


class NotificationLevel(StrEnum):
    """How much of a conversation a follower is told — Slack's and Discord's setting per
    conversation."""

    ALL = "all"
    """Every post. A record's followers and the members of a direct or a group chat."""
    MENTIONS = "mentions"
    """Only what names them — and the threads they took part in. The members of a channel."""
    NOTHING = "nothing"
    """Nothing: they still follow it — posting again does not change their choice."""


@dataclass(kw_only=True)
class Subscription(Entity):
    """`subscriber` follows the conversation of the record `subject_type`/`subject_id`, told
    what `level` says. One told nothing stays — so posting again does not follow it again."""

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
    level: NotificationLevel = field(
        default=NotificationLevel.ALL,
        metadata={"label": {"default": "Notifications", "es": "Notificaciones"}},
    )


@dataclass(kw_only=True)
class Notification(Entity):
    """`recipient` told that a message of a record changed (`change`), by `actor`, because of
    `reason` — read when `read_at` is set. `event_id` is the message event that told it: one
    notification per recipient and event. Each channel it went out through is a `Delivery`."""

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
    thread_id: str = field(
        default="", metadata={"label": {"default": "Thread", "es": "Hilo"}}
    )
    """The thread the message was said in — empty for the main timeline."""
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
