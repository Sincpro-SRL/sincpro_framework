"""`sincpro_framework.conversations` — what people say about a record, opt-in and decoupled: the
core does not import it, and a context that never names it pays nothing.

A message is an entity with its own events (`MessageEvent`, one per change: posted, edited,
deleted, redacted, pinned, reacted to, delivered), stored in tables of its own — one pair for the
whole application, or one per context. The record is never written when somebody talks about it.

    messages = message_table("messages", metadata)
    message_events = message_event_table("message_events", metadata)
    map_aggregates(registry, {Message: messages})
    map_events(registry, MessageEvent, message_events)

    class ResponseOrderMessage(MessageAnswer[Message]): pass
    class CommandPostOrderMessage(PostMessage[Order, ResponseOrderMessage]): pass

    @sales.feature([CommandPostOrderMessage, …])
    class OrderConversation(EntityConversation[Order]): ...

| Piece | What it is |
|---|---|
| `Message`, `MessageEvent`, `MessageChange` | a message, the event of each change, and what changed |
| `MessageAction`, `DeliveryStatus`, `Quote`, `Reaction` | what a caller may do; how a sent message goes; the message a reply quotes; an emoji and who reacted |
| `PostMessage`, `EditMessage`, `ChangeMessage`, `ReactToMessage`, `Timeline`, `MessageRevisions` | the use cases' DTO bases, each with its `ConversationRole` |
| `MessageAnswer`, `TimelineEntry`, `ResponseTimeline`, `ResponseRevisions` | what they answer, typed by the message and event classes |
| `EntityConversation` | the Feature that answers them: `may` (one question per action, also each message's `viewer_can`), `actor_display`, `message_fields`, `attachments_of`, `discard_attachments` |
| `MessageRefused`, `MessageNotFound` | a write the caller may not make (403), a message not there (404) |
| `message_table`, `message_event_table` | the tables — in `conversations.adapters.tables`, as it needs SQLAlchemy |

    domain/       the message, its events, what it refuses
    services/     posting, changing, the timeline, revisions
    adapters/     the tables (SQLAlchemy)
    entrypoint/   the DTO bases and the Feature
"""

from sincpro_framework.conversations.domain.exceptions import MessageNotFound, MessageRefused
from sincpro_framework.conversations.domain.message import (
    APP,
    DeliveryStatus,
    Message,
    MessageAction,
    MessageChange,
    MessageEvent,
    Quote,
    Reaction,
)
from sincpro_framework.conversations.entrypoint.entity_conversation import (
    ChangeMessage,
    ConversationRole,
    EditMessage,
    EntityConversation,
    MessageAnswer,
    MessageRevisions,
    PostMessage,
    ReactToMessage,
    ResponseRevisions,
    ResponseTimeline,
    Timeline,
    TimelineEntry,
)

__all__ = [
    "APP",
    "ChangeMessage",
    "ConversationRole",
    "DeliveryStatus",
    "EditMessage",
    "EntityConversation",
    "Message",
    "MessageAction",
    "MessageAnswer",
    "MessageChange",
    "MessageEvent",
    "MessageNotFound",
    "MessageRefused",
    "MessageRevisions",
    "PostMessage",
    "Quote",
    "ReactToMessage",
    "Reaction",
    "ResponseRevisions",
    "ResponseTimeline",
    "Timeline",
    "TimelineEntry",
]
