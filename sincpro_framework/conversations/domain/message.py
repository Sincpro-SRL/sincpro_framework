"""A message is an entity of its own, with its own events — not a fact of the record it is about.

    message = Message(subject_type="sales.Order", subject_id="0192…", author="ana", body="I paid")
    message.post()                      records MessageEvent(change=POSTED, body="I paid", …)
    message.edit(MessageContent(body="I paid twice"))
    message.react("👍", "luis")
    repository.save(message)            the row, and each event in the message event table

The record's own events say what happened to the record; a message's events say what happened to
the message — posted, edited, deleted, pinned, reacted to, delivered. Two histories, two tables:
the record's is never written when somebody talks about it, so its version does not move.

Every change of a message is one `MessageEvent`, told apart by its `change` — as Slack tells a
`message` apart by its `subtype` —, so a context that wants its own tables declares two classes,
not one per change:

    @dataclass(kw_only=True)
    class SalesMessageEvent(MessageEvent):
        name = "sales.message"

    @dataclass(kw_only=True)
    class SalesMessage(Message):
        event_class = SalesMessageEvent

Where it was said is its `channel`: `app` for the application's own screens, or the project's
own name of another one (`email`, `whatsapp`, `sms`, `prompt`) — open, as the channels a project
adds are its own (`conversations.domain.channels`).
"""

import dataclasses
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, ClassVar, Self

from sincpro_framework.ddd.entity.entity import Entity
from sincpro_framework.ddd.events.domain_event import DomainEvent
from sincpro_framework.messages.content import MessageContent
from sincpro_framework.sincpro_abstractions import DataTransferObject

APP = "app"
"""The channel of what was said in the application's own screens."""


class MessageChange(StrEnum):
    """What one `MessageEvent` says happened to its message."""

    POSTED = "posted"
    """Said for the first time — the event carries the content."""
    EDITED = "edited"
    """Its content replaced — the event carries the new one: a revision."""
    DELETED = "deleted"
    """Shown as deleted, its content left out of every answer; it may be restored."""
    RESTORED = "restored"
    REDACTED = "redacted"
    """Its content and files erased for good — what a deletion that must not be undone is."""
    PINNED = "pinned"
    UNPINNED = "unpinned"
    REACTION_ADDED = "reaction_added"
    REACTION_REMOVED = "reaction_removed"
    DELIVERY_UPDATED = "delivery_updated"
    """A channel said how its delivery goes — sent, delivered, read, failed."""


class MessageAction(StrEnum):
    """What a caller may do on a conversation — what `may` is asked and `viewer_can` answers."""

    POST = "post"
    POST_INTERNAL = "post_internal"
    """Post an internal note: a message the record's people outside never read."""
    READ_INTERNAL = "read_internal"
    EDIT = "edit"
    DELETE = "delete"
    RESTORE = "restore"
    REDACT = "redact"
    PIN = "pin"
    UNPIN = "unpin"
    REACT = "react"
    RECEIVE = "receive"
    """Take a message that arrived through a channel — a provider's webhook (`ReceiveMessage`)."""


class EventPayload(StrEnum):
    """What a message's events carry of what it says."""

    FULL = "full"
    """The text, the files and the cards — a subscriber or a broker needs nothing else, and
    `MessageRevisions` reads each revision from them. The default."""
    REFERENCE = "reference"
    """Only which message changed and how: what it says stays in the message's row, so a
    broker, a log or another service never holds it. Revisions answer what it says now."""


class DeliveryStatus(StrEnum):
    """How a message sent through a channel goes, as the provider says it."""

    QUEUED = "queued"
    SENT = "sent"
    DELIVERED = "delivered"
    READ = "read"
    FAILED = "failed"


class Quote(DataTransferObject):
    """The message a reply answers, as it was when the reply was written."""

    id: str
    author: str = ""
    excerpt: str = ""


class Reaction(DataTransferObject):
    """One emoji on a message: how many reacted with it, and who."""

    emoji: str
    count: int
    by: list[str]
    """The actors, so a screen tells whether the reader is one of them."""


@dataclass(kw_only=True)
class MessageEvent(MessageContent, DomainEvent):
    """Something that happened to a message: its `change`, who did it (`actor`), and the
    content when it is a post or an edit. `subject_type` and `subject_id` name the record the
    message is about, so a subscriber knows where it was said without reading the message."""

    name = "sincpro.conversations.message"

    label: dict[str, str] = field(
        default_factory=lambda: {"default": "Message", "es": "Mensaje"},
        metadata={"label": {"default": "What happened", "es": "Qué pasó"}},
    )
    change: MessageChange = field(
        default=MessageChange.POSTED,
        metadata={"label": {"default": "Change", "es": "Cambio"}, "column": True},
    )
    subject_type: str = field(
        default="",
        metadata={"label": {"default": "About", "es": "Sobre"}, "column": True},
    )
    subject_id: str = field(
        default="",
        metadata={"label": {"default": "Record", "es": "Registro"}, "column": True},
    )
    internal: bool = field(
        default=False, metadata={"label": {"default": "Internal note", "es": "Nota interna"}}
    )
    thread_id: str = field(
        default="", metadata={"label": {"default": "Thread", "es": "Hilo"}}
    )
    """The thread the message is in — empty for the main timeline: who is told of a reply."""
    emoji: str = field(default="", metadata={"label": {"default": "Emoji", "es": "Emoji"}})
    delivery_status: DeliveryStatus | None = field(
        default=None, metadata={"label": {"default": "Delivery", "es": "Entrega"}}
    )
    """How a channel's delivery went, on a `DELIVERY_UPDATED` change — apart from `delivery`,
    which a deliverable event keeps for its own hand-off to a broker."""

    def partition_key(self) -> str:
        """The conversation, not the message: on a broker, every message of one record's
        conversation stays in the order it was said (`shop.Order:0192…`)."""
        if not self.subject_id:
            return self.entity_id
        return f"{self.subject_type}:{self.subject_id}"


@dataclass(kw_only=True)
class Message(MessageContent, Entity):
    """What somebody said about a record — or in a conversation of its own, which is a record
    like any other.

    `author` is who said it (their user id) and `author_display` how they were called then.
    `internal` is a note. `edited_at`, `deleted_at`, `redacted_at`, `pinned` and `reactions`
    are what its changes made of it; each change is also one event (`event_class`).
    """

    event_class: ClassVar[type[MessageEvent]] = MessageEvent
    """The event every change of this message records — the context's own class when it stores
    its messages apart."""
    excerpt_max: ClassVar[int] = 140
    """How much of its text a reply quotes."""
    event_payload: ClassVar[EventPayload] = EventPayload.FULL
    """What its events carry of what it says (`EventPayload`)."""

    subject_type: str = field(
        default="", metadata={"label": {"default": "About", "es": "Sobre"}}
    )
    """The record it is about, as `bounded_context.Entity` — `sales.Order`."""
    subject_id: str = field(
        default="", metadata={"label": {"default": "Record", "es": "Registro"}}
    )
    author: str = field(default="", metadata={"label": {"default": "Author", "es": "Autor"}})
    author_display: str = field(
        default="", metadata={"label": {"default": "Author name", "es": "Nombre del autor"}}
    )
    internal: bool = field(
        default=False, metadata={"label": {"default": "Internal note", "es": "Nota interna"}}
    )
    reply_to: Quote | None = field(
        default=None, metadata={"label": {"default": "In reply to", "es": "En respuesta a"}}
    )
    thread_id: str = field(
        default="", metadata={"label": {"default": "Thread", "es": "Hilo"}}
    )
    """The message it replies under, in a thread — empty for the conversation's main timeline."""
    channel: str = field(
        default=APP, metadata={"label": {"default": "Channel", "es": "Canal"}}
    )
    external_id: str = field(
        default="", metadata={"label": {"default": "Provider id", "es": "Id del proveedor"}}
    )
    """The provider's id of it — the WhatsApp message, the email's Message-ID."""
    delivery: DeliveryStatus | None = field(
        default=None, metadata={"label": {"default": "Delivery", "es": "Entrega"}}
    )
    pinned: bool = field(
        default=False, metadata={"label": {"default": "Pinned", "es": "Fijado"}}
    )
    edited_at: datetime | None = field(
        default=None, metadata={"label": {"default": "Edited", "es": "Editado"}}
    )
    deleted_at: datetime | None = field(
        default=None, metadata={"label": {"default": "Deleted", "es": "Eliminado"}}
    )
    redacted_at: datetime | None = field(
        default=None, metadata={"label": {"default": "Redacted", "es": "Borrado"}}
    )
    reactions: list[Reaction] = field(
        default_factory=list, metadata={"label": {"default": "Reactions", "es": "Reacciones"}}
    )

    def content(self) -> MessageContent:
        """What it says now."""
        return MessageContent(
            body=self.body,
            format=self.format,
            files=list(self.files),
            blocks=list(self.blocks),
            mentions=list(self.mentions),
        )

    def changed(self, change: MessageChange, **values: Any) -> MessageEvent:
        """Record one change of this message, its subject, its thread and `internal` on it, and the
        content when the change carries one (`values`) and the class's `event_payload` is
        `FULL` — with `REFERENCE`, its mentions alone: who it named is not what it says."""
        if type(self).event_payload is EventPayload.REFERENCE:
            values = {
                key: value
                for key, value in values.items()
                if key not in ("body", "format", "files", "blocks")
            }
        event = type(self).event_class(
            change=change,
            subject_type=self.subject_type,
            subject_id=self.subject_id,
            internal=self.internal,
            thread_id=self.thread_id,
            **values,
        )
        return self.record(event)  # type: ignore[return-value]

    def post(self) -> MessageEvent:
        """Its first event: what it says, posted."""
        content = self.content()
        return self.changed(
            MessageChange.POSTED,
            body=content.body,
            format=content.format,
            files=content.files,
            blocks=content.blocks,
            mentions=content.mentions,
        )

    def edit(self, content: MessageContent) -> MessageEvent:
        """Its content replaced: a revision, the old one still in its events."""
        self.body, self.format = content.body, content.format
        self.files, self.blocks, self.mentions = (
            content.files,
            content.blocks,
            content.mentions,
        )
        self.edited_at = datetime.now(UTC)
        return self.changed(
            MessageChange.EDITED,
            body=content.body,
            format=content.format,
            files=content.files,
            blocks=content.blocks,
            mentions=content.mentions,
        )

    def delete(self) -> MessageEvent:
        """Shown as deleted from now on; its content stays, so it may be restored."""
        self.deleted_at = datetime.now(UTC)
        return self.changed(MessageChange.DELETED)

    def restore(self) -> MessageEvent:
        """Shown again as it was."""
        self.deleted_at = None
        return self.changed(MessageChange.RESTORED)

    def redact(self) -> MessageEvent:
        """Its content and files erased from the message — for good; its events keep only that
        it was redacted, and a read of its revisions answers them empty."""
        self.body, self.files, self.blocks, self.mentions = "", [], [], []
        self.redacted_at = datetime.now(UTC)
        return self.changed(MessageChange.REDACTED)

    def pin(self) -> MessageEvent:
        self.pinned = True
        return self.changed(MessageChange.PINNED)

    def unpin(self) -> MessageEvent:
        self.pinned = False
        return self.changed(MessageChange.UNPINNED)

    def react(self, emoji: str, actor: str) -> MessageEvent | None:
        """`actor` reacts with `emoji` — none when they already had: a second click changes
        nothing."""
        held = {one.emoji: list(one.by) for one in self.reactions}
        if actor in held.get(emoji, []):
            return None
        held.setdefault(emoji, []).append(actor)
        self.reactions = [Reaction(emoji=e, count=len(by), by=by) for e, by in held.items()]
        return self.changed(MessageChange.REACTION_ADDED, emoji=emoji)

    def unreact(self, emoji: str, actor: str) -> MessageEvent | None:
        """`actor` takes `emoji` back — none when they had not reacted with it. An emoji nobody
        holds any more is gone."""
        held = {one.emoji: list(one.by) for one in self.reactions}
        if actor not in held.get(emoji, []):
            return None
        held[emoji].remove(actor)
        self.reactions = [
            Reaction(emoji=e, count=len(by), by=by) for e, by in held.items() if by
        ]
        return self.changed(MessageChange.REACTION_REMOVED, emoji=emoji)

    def delivered(self, status: DeliveryStatus, external_id: str = "") -> MessageEvent:
        """What a channel said of its delivery — the provider's id, the first time it is known."""
        self.delivery = status
        self.external_id = external_id or self.external_id
        return self.changed(MessageChange.DELIVERY_UPDATED, delivery_status=status)

    def quoted(self) -> Quote:
        """This message as a reply quotes it: its author and the start of its text."""
        text = " ".join(self.plain().split())
        excerpt = text if len(text) <= self.excerpt_max else f"{text[: self.excerpt_max]}…"
        return Quote(id=self.id, author=self.author_display or self.author, excerpt=excerpt)

    def shown(self) -> Self:
        """A copy as a reader is answered it: its content left out while it is deleted. The
        stored message is never touched."""
        if self.deleted_at is None:
            return self
        return dataclasses.replace(self, body="", files=[], blocks=[], mentions=[])
