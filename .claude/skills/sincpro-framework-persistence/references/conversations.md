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
- `Timeline(id, include_events=True, cursor=, limit=50)`: two keyset reads a page, merged by
  UUIDv7 id; the cursor is the last id answered. Internal notes the caller does not read are
  filtered by the database.

## 3. Event-driven

```python
@sales.feature([SalesMessageEvent])
class SalesNotifications(MessageNotifications):
    def receives(self, subscription, event) -> bool:
        return not event.internal or is_staff(subscription.subscriber)

    def channels_for(self, subscription, event) -> list[tuple[Channel, str]]:
        return [(self.email, email_of(subscription.subscriber))]


@sales.feature([QueryMyInbox, CommandReadMyNotifications])
class MyInbox(NotificationInbox): pass
```

- Map `Subscription`, `Notification`, `ReadMarker` with `subscription_table`,
  `notification_table`, `read_marker_table` (or subclasses named by `subscription_class` /
  `notification_class`).
- A post makes its author a follower; every follower but the actor, not muted, that `receives`
  it gets a `Notification` and is sent through `channels_for`. A channel that raises is a
  `FAILED` `Delivery`; the others still send.
- `Channel.send(OutboundMessage) -> Delivery` is the port for email, WhatsApp (templates as a
  `TemplateBlock`), SMS, push or a prompt. `adapters.in_memory_channel.InMemoryChannel` keeps
  what it sends, for tests.
- Run it after the commit (`publish_on_commit`): telling people never slows nor refuses a post.
