# Conversations: what people say about a record

People talk about records: a customer asks about an order, the staff leave an internal note on a
payment, a supplier answers by WhatsApp. `sincpro_framework.conversations` is that conversation,
opt-in: the core never imports it, and a context that never names it pays nothing.

```text
PostMessage ──> Message (an entity) ──save──> messages table
                   │ records
                   └─> MessageEvent(change=POSTED) ──> message_events table ──publish──> MessageNotifications
                                                                                         ├─> Subscription (author follows)
                                                                                         ├─> Notification per follower
                                                                                         └─> Channel.send (email, WhatsApp, …)
```

| Term | What it is | As the industry calls it |
|---|---|---|
| `Message` | What somebody said about a record — an entity of its own | Slack, Twilio Conversations, Microsoft Graph `message` |
| `MessageEvent` + `MessageChange` | One change of a message: posted, edited, deleted, restored, redacted, pinned, unpinned, reaction added or removed, delivery updated | Slack's `message` + `subtype` |
| `internal` | A note the record's people outside never read | Zendesk's internal note |
| redaction | Content and its revisions erased for good | Matrix and Zendesk redaction |
| `Subscription` + `SubscriptionReason` | Who follows a record's conversation, and why | GitHub's subscription and notification `reason`; Odoo's followers |
| `Notification` | One person told one thing | GitHub, Knock, Novu |
| `ReadMarker` | How far a person read | Slack's `last_read` |
| `Channel` | A way out — email, WhatsApp, SMS, push, a prompt | Novu and Knock channels |
| `viewer_can` | What the reader may do with a message now | GitHub's `viewerCan*` |

## 1. A message is an entity, with its own events

A message is not a fact of the record it is about: the record's events say what happened to the
record; a message's events say what happened to the message. Two histories, two tables. Posting
never writes the record, so its version does not move, its `before_save` does not run, and
whoever edits it at the same time never conflicts.

Every change of a message is **one** event class, `MessageEvent`, told apart by its `change`. A
context that wants its own tables therefore declares two classes — not one per change:

```python
@dataclass(kw_only=True)
class SalesMessageEvent(MessageEvent):
    name = "sales.message"


@dataclass(kw_only=True)
class SalesMessage(Message):
    event_class = SalesMessageEvent
    priority: str = ""                      # a field of the context's own: a column of its table
```

### Where they are stored

```python
from sincpro_framework.conversations.adapters.tables import message_event_table, message_table

# one pair of tables for the whole application
map_aggregates(registry, {Message: message_table("messages", metadata)})
map_events(registry, MessageEvent, message_event_table("message_events", metadata))

# or one pair per context
map_aggregates(registry, {SalesMessage: message_table("sales_messages", metadata,
                                                     Column("priority", Text, default=""))})
map_events(registry, SalesMessageEvent, message_event_table("sales_message_events", metadata))
```

Map `Message` once for the shared tables, or a subclass per context for their own — not both in
one application: a mapped class's subclass is mapped as its extension.

| Table | Rows | Read by |
|---|---|---|
| `message_table` | one per message, as its changes left it | a timeline page: `(subject_type, subject_id, id)` |
| `message_event_table` | one per change | revisions: `(entity_id, id)`; a subscriber: `(subject_type, subject_id, id)` |

`subject_type` is `bounded_context.Entity` (`sales.Order`), so one shared table never mixes two
contexts' `Order`.

## 2. The use cases

The DTO bases, one Feature. Which classes are read is what the responses name — nothing else is
declared:

```python
class ResponseSalesMessage(MessageAnswer[SalesMessage]): pass
class ResponseOrderTimeline(ResponseTimeline[SalesMessage, SalesEvent]): pass    # with the record's history
class ResponseSalesRevisions(ResponseRevisions[SalesMessage, SalesMessageEvent]): pass

class CommandPostOrderMessage(PostMessage[Order, ResponseSalesMessage]):
    priority: str = ""                                    # copied to SalesMessage.priority
class CommandEditOrderMessage(EditMessage[Order, ResponseSalesMessage]): pass
class CommandChangeOrderMessage(ChangeMessage[Order, ResponseSalesMessage]): pass
class CommandReactToOrderMessage(ReactToMessage[Order, ResponseSalesMessage]): pass
class QueryOrderTimeline(Timeline[Order, ResponseOrderTimeline]): pass
class QueryOrderMessageRevisions(MessageRevisions[Order, ResponseSalesRevisions]): pass
class CommandFollowOrder(FollowConversation[Order, ResponseFollow[Subscription]]): pass
class CommandReadOrder(MarkConversationRead[Order, ResponseReadMarker[ReadMarker]]): pass


@sales.feature([CommandPostOrderMessage, CommandEditOrderMessage, CommandChangeOrderMessage,
                CommandReactToOrderMessage, QueryOrderTimeline, QueryOrderMessageRevisions,
                CommandFollowOrder, CommandReadOrder])
class OrderConversation(EntityConversation[Order]):
    def may(self, action, message, dto) -> bool:
        if action in (MessageAction.POST_INTERNAL, MessageAction.READ_INTERNAL):
            return "staff" in (self.context.get("roles") or [])
        return super().may(action, message, dto)
```

| DTO | Does | Role in the contract |
|---|---|---|
| `PostMessage` | a message, a note (`internal`), a reply (`reply_to`, quoted as it is now), with files, cards and mentions | `post_message` |
| `EditMessage` | a new revision; files left out are discarded | `edit_message` |
| `ChangeMessage` | `action`: delete, restore, redact, pin, unpin | `change_message` |
| `ReactToMessage` | an emoji, or `remove=True` to take it back | `react_to_message` |
| `Timeline` | a page newest first; `include_events=False` for the messages alone | `timeline` |
| `MessageRevisions` | the message and what it said each time | `message_revisions` |
| `FollowConversation` | the caller follows the record's conversation, or mutes it | `follow` |
| `MarkConversationRead` | the caller read it up to one message — a marker only moves forward | `mark_read` |

Every write answers `MessageAnswer`: the message as the reader sees it, and `viewer_can` — the
actions `may` allows that its state leaves (a deleted message is restored, not edited; a pinned
one unpinned). A screen draws its buttons from it and never re-derives the rules.

A deleted message is answered with its content left out; restored, it says what it said. A
redacted one is erased for good: its content, its files (handed to `discard_attachments`), and
the content of its revisions.

### The timeline

```python
page = sales(QueryOrderTimeline(id=order.id))                       # the newest fifty
older = sales(QueryOrderTimeline(id=order.id, cursor=page.cursor))  # the fifty before
```

Each entry is a message (with its `viewer_can`) or one of the record's events. A page is **two
reads**, the first page or the thousandth: the record's messages by their index and its events by
theirs, each resumed past the cursor as a keyset, then merged by id — ids are UUID v7 in both
tables, so ordering by id is ordering by time, and the cursor (the last id answered) is one point
in both. A note the caller does not read is left out by the database, never after the page is cut.

## 3. What the project decides

Each is a method of `EntityConversation` to override:

| Method | Default |
|---|---|
| `may(action, message, dto)` | everybody who reads the record may do everything, but editing, deleting, restoring and redacting are the author's |
| `actor_display(dto)` | `""` — the name a message is signed with, stored as it was then |
| `message_fields(dto)` | the fields the project's `PostMessage` adds that its message class declares |
| `attachments_of(dto)` | refuses files: what an upload id means is the project's |
| `discard_attachments(files, dto)` | nothing — called for a post not stored, files an edit leaves out, a redaction |

Refusals are `MessageRefused` (403) and `MessageNotFound` (404) — a note the caller does not read
is not found, not refused.

## 4. Event-driven: followers, notifications, channels

Telling people is a subscriber of the messages' events — after the commit (`publish_on_commit`),
in the same process or a worker —, never part of the write: posting is never slower nor refused
because somebody is to be told.

```python
@sales.feature([SalesMessageEvent])
class SalesNotifications(MessageNotifications):
    def receives(self, subscription, event) -> bool:
        return not event.internal or self.directory.is_staff(subscription.subscriber)

    def channels_for(self, subscription, event) -> list[tuple[Channel, str]]:
        email = self.directory.email_of(subscription.subscriber)
        return [(self.email, email)] if email else []
```

1. An event already told tells nobody again — a broker delivers at least once; a notification
   is one per recipient and event (`event_id`).
2. A post makes its author a follower (`SubscriptionReason.AUTHOR`).
3. Each follower but the one who did it, not muted, that `receives` it: a `Notification` with the
   reason they follow.
4. Through each channel `channels_for` gives: sent, each `Delivery` kept on the notification — a
   channel that raises is a `FAILED` delivery, the others still sent.

| Hook | Default |
|---|---|
| `notifies(event)` | a post |
| `receives(subscription, event)` | everybody, but an internal note tells nobody until the project says who reads notes |
| `channels_for(subscription, event)` | none: the notification is stored, the inbox shows it |

**The inbox.** `NotificationInbox` answers `Inbox` (a keyset page newest first and the `unread`
badge) and `MarkNotificationsRead` (some ids, or every unread one).

**Channels.** `Channel` is one port — `send(OutboundMessage) -> Delivery` — that a provider
implements: email, WhatsApp, SMS, push, a webhook, a language model's prompt. What it sends is
what any message says (`sincpro_framework.messages`): text in a format, files, cards — a WhatsApp
template is a `TemplateBlock`. What a provider reports later comes back as
`message.delivered(DeliveryStatus.READ, external_id)`, one more event of the message.
`conversations.adapters.in_memory_channel.InMemoryChannel` keeps what it sends.

The tables: `subscription_table`, `notification_table`, `read_marker_table` — the framework's
`Subscription`, `Notification` and `ReadMarker`, or a subclass per context named by the Features
(`subscription_class`, `notification_class`) and the responses (`ResponseFollow[...]`,
`ResponseReadMarker[...]`, `ResponseInbox[...]`).

## Why it is built this way

**Separate tables, because a message is an entity.** In the record's event table, a message would
be a fact that cannot change: every edit, pin and reaction another fact folded at read, a
timeline one read for the facts and another for their changes, and the record's history full of
talk. As an entity, a message is read as it is now, its history is its own, and the record's
history says what happened to the record.

**One event class, a `change` per kind.** Per-context tables then cost two classes, and a
subscriber filters one column — Slack's `message` and `subtype`.

**One permission question.** `may(action, message, dto)` is asked for every action, and its
answers are what `viewer_can` publishes: the server and the screen never disagree about who may do
what.

**Telling is downstream.** Notifications, subscriptions and channels react to the messages'
events. A broker that is down, a provider that fails, a follower with no email: none of them
touch the write of the message.

Code: `sincpro_framework/conversations` — `domain/` (message, events, subscriptions, channel
port), `services/` (posting, changing, timeline, revisions, notifying, reading), `adapters/`
(tables, in-memory channel), `entrypoint/` (the DTO bases, `EntityConversation`, the event-driven
Features). Tests: `tests/conversations/`.
