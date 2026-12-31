"""`sincpro_framework.plugins.conversations` — what people say about a record, opt-in and decoupled: the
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
| `FollowConversation`, `MarkConversationRead`, `ResponseFollow`, `ResponseReadMarker` | follow or mute a record's conversation; how far the caller read it |
| `Subscription`, `SubscriptionReason`, `Notification`, `ReadMarker` | who follows, why, what each one was told, how far each one read |
| `ConversationEvents` | the subscriber of the messages' events that tells the followers: `notifies`, `receives`, `channels_for` |
| `NotificationInbox`, `Inbox`, `MarkNotificationsRead`, `ResponseInbox` | the caller's notifications, and the unread badge |
| `Channel`, `OutboundMessage`, `Delivery` | the port a provider implements — email, WhatsApp, SMS, push, a prompt; `conversations.adapters.in_memory_channel.InMemoryChannel` keeps what it sends |
| `ConversationSummary`, `ConversationListing`, `ConversationList`, `ResponseConversations`, `ConversationItem` | each record's conversation in one row — «Por responder» (`awaiting_reply`) by the project's `answers` —, and the caller's list of conversations |
| `EventPayload` | what a message's events carry of what it says: `FULL` or `REFERENCE` |
| `find_conversation_problems` | what the conversations a bus registered leave that will hurt — read at startup |
| `message_table`, `message_event_table`, `subscription_table`, `notification_table`, `read_marker_table`, `summary_table` | the tables — in `conversations.adapters.tables`, as it needs SQLAlchemy |

    domain/       the message and its events; subscriptions, notifications, read markers;
                  the channel port; what it refuses
    services/     posting, changing, the timeline, revisions; notifying and following; reading
    adapters/     the tables (SQLAlchemy), the in-memory channel
    entrypoint/   the DTO bases, `EntityConversation`, and the event-driven Features
"""

from sincpro_framework.plugins.conversations.domain.channels import (
    Channel,
    Delivery,
    OutboundMessage,
    Receipt,
)
from sincpro_framework.plugins.conversations.domain.chat import Chat, ChatAction, ChatKind
from sincpro_framework.plugins.conversations.domain.exceptions import (
    MessageNotFound,
    MessageRefused,
)
from sincpro_framework.plugins.conversations.domain.message import (
    APP,
    DeliveryStatus,
    EventPayload,
    Message,
    MessageAction,
    MessageChange,
    MessageEvent,
    Quote,
    Reaction,
)
from sincpro_framework.plugins.conversations.domain.subscription import (
    Notification,
    NotificationLevel,
    ReadMarker,
    Subscription,
    SubscriptionReason,
)
from sincpro_framework.plugins.conversations.domain.summary import ConversationSummary
from sincpro_framework.plugins.conversations.entrypoint.chats import (
    ChangeChatMembers,
    ChatAnswer,
    ChatConversation,
    ChatDirectory,
    ChatItem,
    ChatList,
    ChatRole,
    EditChat,
    OpenChat,
    OpenDirectChat,
    ResponseChats,
)
from sincpro_framework.plugins.conversations.entrypoint.deliveries import (
    ChannelDeliveries,
    RecordDelivery,
    ResendDeliveries,
    ResponseDeliveries,
    ResponseDelivery,
)
from sincpro_framework.plugins.conversations.entrypoint.entity_conversation import (
    ChangeMessage,
    ConversationRole,
    EditMessage,
    EntityConversation,
    FollowConversation,
    MarkConversationRead,
    MessageAnswer,
    MessageRevisions,
    PostMessage,
    ReactToMessage,
    ReceiveMessage,
    ResponseFollow,
    ResponseReadMarker,
    ResponseRevisions,
    ResponseTimeline,
    Timeline,
    TimelineEntry,
)
from sincpro_framework.plugins.conversations.entrypoint.notifications import (
    ConversationEvents,
    Inbox,
    MarkNotificationsRead,
    NotificationInbox,
    ResponseInbox,
    ResponseNotificationsRead,
)
from sincpro_framework.plugins.conversations.entrypoint.problems import (
    find_conversation_problems,
)
from sincpro_framework.plugins.conversations.entrypoint.summaries import (
    ConversationItem,
    ConversationList,
    ConversationListing,
    ResponseConversations,
)

__all__ = [
    "APP",
    "ChangeChatMembers",
    "ChangeMessage",
    "Channel",
    "ChannelDeliveries",
    "Chat",
    "ChatAction",
    "ChatAnswer",
    "ChatConversation",
    "ChatDirectory",
    "ChatItem",
    "ChatKind",
    "ChatList",
    "ChatRole",
    "ConversationEvents",
    "ConversationItem",
    "ConversationList",
    "ConversationListing",
    "ConversationRole",
    "ConversationSummary",
    "Delivery",
    "DeliveryStatus",
    "EditChat",
    "EditMessage",
    "EntityConversation",
    "EventPayload",
    "FollowConversation",
    "Inbox",
    "MarkConversationRead",
    "MarkNotificationsRead",
    "Message",
    "MessageAction",
    "MessageAnswer",
    "MessageChange",
    "MessageEvent",
    "MessageNotFound",
    "MessageRefused",
    "MessageRevisions",
    "Notification",
    "NotificationInbox",
    "NotificationLevel",
    "OpenChat",
    "OpenDirectChat",
    "OutboundMessage",
    "PostMessage",
    "Quote",
    "Reaction",
    "ReactToMessage",
    "ReadMarker",
    "Receipt",
    "ReceiveMessage",
    "RecordDelivery",
    "ResendDeliveries",
    "ResponseChats",
    "ResponseConversations",
    "ResponseDeliveries",
    "ResponseDelivery",
    "ResponseFollow",
    "ResponseInbox",
    "ResponseNotificationsRead",
    "ResponseReadMarker",
    "ResponseRevisions",
    "ResponseTimeline",
    "Subscription",
    "SubscriptionReason",
    "Timeline",
    "TimelineEntry",
    "find_conversation_problems",
]
