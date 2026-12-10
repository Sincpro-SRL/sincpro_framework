# Conversations on a record — recipe

`sincpro_framework.conversations` is opt-in: the core never imports it. Depth:
`docs/conversations/README.md`.

## 1. Classes and tables

```python
from dataclasses import dataclass
from sincpro_framework.conversations import Message, MessageEvent
from sincpro_framework.conversations.adapters.tables import message_event_table, message_table


@dataclass(kw_only=True)
class SalesMessageEvent(MessageEvent):
    name = "sales.message"


@dataclass(kw_only=True)
class SalesMessage(Message):
    event_class = SalesMessageEvent
    priority: str = ""          # the context's own field — a column of its table


map_aggregates(registry, {SalesMessage: message_table("sales_messages", metadata,
                                                     Column("priority", Text, default=""))})
map_events(registry, SalesMessageEvent, message_event_table("sales_message_events", metadata))
```

- One shared pair: map `Message` and `MessageEvent` themselves. One pair per context: map the
  subclasses. Never both — a mapped class's subclass is mapped as its extension.
- A message is never stored in the record's event table, and posting never saves the record.
- Every change is one `MessageEvent` with `change: MessageChange` — filter on that column.

## 2. The Feature

```python
class ResponseSalesMessage(MessageAnswer[SalesMessage]): pass
class ResponseOrderTimeline(ResponseTimeline[SalesMessage, SalesEvent]): pass
class ResponseSalesRevisions(ResponseRevisions[SalesMessage, SalesMessageEvent]): pass

class CommandPostOrderMessage(PostMessage[Order, ResponseSalesMessage]):
    priority: str = ""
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

The message class is what `MessageAnswer[...]` names; the record's event class is what
`ResponseTimeline[..., E]` names. Nothing else is declared.

| Override | Default |
|---|---|
| `may(action, message, dto)` | all allowed, but edit/delete/restore/redact are the author's; its answers are `viewer_can` |
| `viewer()` | `context["user_id"]` |
| `actor_display(dto)` | `""` |
| `message_fields(dto)` | the DTO's extra fields the message class declares |
| `attachments_of(dto)` | refuses files |
| `discard_attachments(files, dto)` | nothing |

- `ChangeMessage.action`: delete (content hidden, restorable), restore, redact (content, files
  and revisions erased for good), pin, unpin.
- `Timeline(id, include_events=True, cursor=, after=, limit=50)`: two keyset reads a page
  (after the record's own read), merged by UUIDv7 id; the cursor is the last id answered.
  `after=` answers what is newer than an id, oldest first. Internal notes the caller does not
  read are filtered by the database. Measured on Postgres with 100k messages on one record:
  3 statements and ~8–10 ms a page, the 2nd page or the 1000th.
- Live: a timeline answers `topic` (`conversation:<context>.<Entity>:<id>`) and `position`; the
  inbox answers `inbox:<context>:<user>`. The conversation tells its topic after the commit (at
  once outside a unit of work, never after a rollback); `ConversationEvents` tells the inbox per
  notification; a screen listens on `GET /changes?topic=…&topic=…` and reads `after` its
  newest entry when the position moved.
- Reactions never conflict: a stale save reads the message again and reacts over it.
- Limits (`body_max`, `files_max`, `blocks_max`, `mentions_max` on the message class) are in the
  contract as `maxLength`/`maxItems` on `PostMessage`/`EditMessage`.
- Refusals are told in the caller's language (`lang` / `Accept-Language`; en, es).
- `conversations.find_problems(bus)`: default `may` (notes open to every reader), no
  `ConversationEvents`, a kept class the repository does not read.
- A message event's `partition_key()` is its conversation: Kafka's key (`keyed_by_partition`)
  and a FIFO queue's group keep a record's messages in order.
- REST: `@rest.resource("/orders")` on the conversation → `GET`/`POST /orders/{id}/messages`,
  `PATCH /orders/{id}/messages/{message_id}`, `POST …/{message_id}/{action}` (no body),
  `PUT …/{message_id}/reactions/{emoji}`, `GET …/{message_id}/revisions`, `PUT /orders/{id}/following`,
  `PUT /orders/{id}/read`.
- Tables: one pair per deployment — `map_aggregates(registry, {Message: messages, SalesMessage:
  messages, BillingMessage: messages})`; each row stores its class (`extension_type`), so each
  context reads only its own. A context on its own database keeps its own pair.
- `FollowConversation(following=False)` stops following; `ResponseFollow.subscription` is then
  `None`.

## 3. Event-driven

```python
@sales.feature([SalesMessageEvent])
class SalesConversationEvents(ConversationEvents):
    summary_class = ConversationSummary          # «Por responder»; none kept without it

    def answers(self, event) -> bool:            # default True: every post answers
        return is_staff(event.actor)

    def receives(self, subscription, event) -> bool:
        return not event.internal or is_staff(subscription.subscriber)

    def channels_for(self, subscription, event) -> list[tuple[Channel, str]]:
        return [(self.email, email_of(subscription.subscriber))]


@sales.feature([QueryMyInbox, CommandReadMyNotifications])
class MyInbox(NotificationInbox): pass


class ResponseMyConversations(ResponseConversations[ConversationSummary]): pass
class QueryMyConversations(ConversationList[ResponseMyConversations]): pass

@sales.feature([QueryMyConversations])
class MyConversations(ConversationListing): pass
```

- A bus takes one Feature per event: `ConversationEvents` is the only subscriber of the message
  event, and does followers, notifications, channels and summaries.

- Map `Subscription`, `Notification`, `ReadMarker` with `subscription_table`,
  `notification_table`, `read_marker_table` (or subclasses named by `subscription_class` /
  `notification_class`).
- A post makes its author a follower, and the people it mentions (`mentioned(event)`: the
  mentions of a `User` entity by default); every follower but the actor, not muted, that `receives`
  it gets a `Notification` and is sent through `channels_for`. A channel that raises is a
  `FAILED` `Delivery`; the others still send.
- `Channel.send(OutboundMessage) -> Delivery` is the port for email, WhatsApp (templates as a
  `TemplateBlock`), SMS, push or a prompt. `adapters.in_memory_channel.InMemoryChannel` keeps
  what it sends, for tests.
- Run it after the commit (`publish_on_commit`): telling people never slows nor refuses a post.
  For a broker the message event is deliverable with a versioned name —
  `class SalesMessageEvent(DeliverableEventMixin, MessageEvent): name = "sales.message.v1"` —
  and a cron calls `PublishOnCommit(...).redeliver(repository, SalesMessageEvent)` for what a
  crash left unstamped. Notifications are one per recipient and event; a summary takes an event
  once (`last_event_id`), so a redelivery repeats nothing.
- `ConversationSummary` (`summary_table`): messages, last message/author/excerpt,
  `awaiting_reply` + `awaiting_since`; notes change nothing. A back office counts and filters it
  with its own `Search`.
- `Message.event_payload = EventPayload.REFERENCE`: events carry no text/files/cards (mentions
  stay); the subscriber reads the row (`ConversationEvents.message_class`).
