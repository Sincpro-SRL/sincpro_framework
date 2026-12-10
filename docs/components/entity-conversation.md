# `EntityConversation[T]`

## 1. What it is for

People talking about a record: messages, internal notes, replies, files, cards, reactions,
followers, notifications. A message is an entity of its own, in its own table — posting never
writes the record. Not a chat between people with no record: that is a context of its own.

## 2. What the project writes

A message class (its event says what subscribers hear), the DTOs, the Feature, and
`ConversationEvents` for followers and notifications:

```python
from sincpro_framework.conversations import (
    ConversationEvents,
    EntityConversation,
    Message,
    MessageEvent,
)
from sincpro_framework.ddd.events import DeliverableEventMixin
from sincpro_framework.entrypoints import rest


@dataclass(kw_only=True)
class SalesMessageEvent(DeliverableEventMixin, MessageEvent):
    name = "sales.message.v1"


@dataclass(kw_only=True)
class SalesMessage(Message):
    event_class = SalesMessageEvent


@sales.feature([CommandPostOrderMessage, QueryOrderTimeline, …])
@rest.resource("/orders")
class OrderConversation(EntityConversation[Order]): ...


@sales.feature([SalesMessageEvent])
class SalesConversationEvents(ConversationEvents):
    message_class = SalesMessage
```

The message tables are one for the deployment: `map_aggregates(registry, {Message: t,
SalesMessage: t})`, one `map_events(registry, MessageEvent, events)` for every context's event.
The context's repository publishes on commit — `Repository(database,
publish_on_commit=PublishOnCommit(publisher))` — to a publisher whose subscriber is the bus.

## 3. What it gets

`Timeline`, `PostMessage`, `EditMessage`, `ChangeMessage`, `ReactToMessage`, `MessageRevisions`,
`FollowConversation`, `MarkConversationRead` — each with the role of its name.

## 4. Its REST resource

Under its record: `GET`/`POST /orders/{id}/messages`, `PATCH /orders/{id}/messages/{message_id}`,
`POST …/{message_id}/{action}`, `PUT …/{message_id}/reactions/{emoji}`, `GET …/revisions`,
`PUT /orders/{id}/following`, `PUT /orders/{id}/read`. `segments={"messages": "mensajes"}` in the
project's language.

## 5. Its events and notices

Every change of a message is a `MessageEvent` (`change`: posted, edited, …) in the messages'
event table. The conversation tells `conversation:<ctx>.<Entity>:<id>` once the write committed;
`ConversationEvents` hears the events after the commit and tells each inbox.

## 6. What to override

`may(action, message, dto)` (who does what — notes are open to every reader by default),
`actor_display`, `message_fields`, `attachments_of`, `discard_attachments`; in
`ConversationEvents`, `receives`, `answers`, `channels_for`.

## 7. The trace of one request

```text
POST /sales/orders/0192…/messages {"body": "Paid?"}
  -> OrderConversation.post_message    may(POST), the message saved in its table
  -> after the commit: the topic told; the event published (publish_on_commit)
  -> SalesConversationEvents           followers, notifications, channels, the inbox told
  <- MessageAnswer                     the message and what the caller may do with it
another screen: /changes says another position -> GET …/messages?after=<newest>
```

## 8. What `find_problems` checks

`conversations.find_problems(bus)`: the default `may`, no `ConversationEvents`, a message class
whose events nobody hears, an event that is not deliverable, a class the repository does not map.
Depth: [conversations](../conversations/README.md).
