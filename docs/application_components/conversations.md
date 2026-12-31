# Record conversations

A conversation attaches messages, notes, followers and notifications to a business record: an
order, an invoice, a ticket. `EntityConversation[T]` answers the conversation's use cases for
the entity `T`; `ConversationEvents` reacts to every committed message change; the inbox and the
list of conversations answer what each person still has to read or answer. The record itself is
never written when somebody talks about it.

## The problem

A customer asks on order SO-1042 whether her payment arrived. Ana, in collections, leaves an
internal note: "Bank confirms tomorrow". Next morning Luis, in sales, answers the customer. The
sales manager wants a list of every order whose customer is still waiting for an answer, oldest
first.

Without a component for this, each piece lands somewhere different. The question sits in one
person's mailbox. The note is a `comments` text field on the order, so writing it bumps the
order's version and collides with the clerk who is editing the delivery address. The email to
the customer is sent inside the request that saved the comment, so a mail server outage refuses
the comment. The "waiting for an answer" list is a query that scans every message of every order.
The screen polls every few seconds and still shows a stale timeline.

The conversation component keeps one history per record, separates what was said from who is
told about it, and tells open screens only that something changed, so they read again through
the same authorized read.

## The engineering concept

The pattern is the **record chatter**: an activity stream attached to a business object. Odoo
calls it [`mail.thread`](https://www.odoo.com/documentation/17.0/developer/reference/backend/mixins.html);
the W3C models the same idea as an [Activity Streams 2.0](https://www.w3.org/TR/activitystreams-core/)
activity with an `actor`, an `object` and a `target`. Four established ideas sit underneath:

- **Followers and notification fan-out**: who subscribed to the record, and why, decides who is
  told. GitHub publishes the reason with each
  [notification](https://docs.github.com/en/rest/activity/notifications).
- **Event notification versus event-carried state transfer**: Martin Fowler's
  [What do you mean by "Event-Driven"?](https://martinfowler.com/articles/201701-event-driven.html)
  separates an event that says "something changed, ask me" from one that carries the new state.
- **A read model maintained by a subscriber**: the
  [CQRS](https://martinfowler.com/bliki/CQRS.html) idea of a query-shaped table kept up to date
  from events. "Awaiting reply" is such a table.
- **At-least-once delivery with an idempotent consumer**: the
  [Idempotent Consumer](https://microservices.io/patterns/communication-style/idempotent-consumer.html)
  pattern makes a redelivered event harmless.

## How the industry solves it

| Approach | How it works | Trade-off |
|---|---|---|
| Odoo `mail.thread` | `mail.message` rows point at `res_model`/`res_id`; followers live in `mail.followers`; posting creates the notifications and the outgoing mail records in the same transaction as the message; the bus pushes message data to open clients | Mature and integrated. The post and its fan-out share one transaction, and the pushed data travels outside the read that applies access rules. |
| A comments table per model (django-contrib-comments, Rails `has_many :comments`) | One row per comment with a foreign key to the record | Simple. Followers, unread state, channels and live updates are each written by hand. |
| Chat platforms (Slack, Intercom) | A conversation is a first-class object; each message has a type or subtype; events and webhooks announce changes | Rich messaging. The business record is an external reference, so record access rules do not govern the conversation. |
| Notification services (Knock, Novu) | A workflow engine fans one trigger out to per-channel messages with delivery state | Strong delivery tracking. The conversation itself and its history live elsewhere. |

## How Sincpro does it, and why

**A message is an entity with its own events.** A message is not a fact of the record: the
record's events say what happened to the order; a message's events say what happened to the
message. They live in two tables. Posting never writes the record, so its version does not move,
its `before_save` does not run, and the clerk editing the address never conflicts with a person
writing a comment. Edits, deletes, pins and reactions change the message and record one
`MessageEvent` each.

**One event class, told apart by `change`.** Every change of a message is a `MessageEvent` with a
`MessageChange` (posted, edited, deleted, restored, redacted, pinned, unpinned, reaction added or
removed, delivery updated), as Slack tells messages apart by `subtype`. A bounded context
declares two classes, its message and its event, not one per change.

**The record's reach is the conversation's reach.** Every operation reads the record within the
caller's reach first (`record_within_reach`). A caller who cannot read the record, because of a
tenant filter or a record rule, neither reads nor writes what is said about it. An internal note
the caller may not read is excluded by the query itself, never by trimming a page afterwards, so
pages stay full and cursors stay right.

**One permission question.** `may(action, message, dto)` is asked for every `MessageAction`. Its
answers are also published on each message as `viewer_can`, so the server and the screen never
disagree about which buttons exist.

**Writing a message is separate from telling people.** The post saves the message and its event
and returns. `ConversationEvents` hears the committed event through `publish_on_commit`, in the
same process or in a worker behind a broker, and writes followers, notifications, deliveries and
the summary. A broker that is down, a provider that fails or a follower without an email never
slows or refuses the post. Odoo does both in one transaction; Sincpro splits them because the
fan-out grows with the number of followers and channels, and the person who wrote the message
does not wait for it.

**Every step of the fan-out is idempotent.** A broker delivers at least once, so a notification
is unique per recipient and event, a delivery per notification and channel, a subscription per
person and record, and a summary remembers the last 32 events it took. A redelivered event tells
nobody twice and sends only what stayed queued.

**The live stream only says "read again".** After a write commits, the conversation tells its
topic (`conversation:sales.Order:<id>`) a new position. The stream carries the topic and the
position, never the message. The screen reads `after` the newest entry it shows, through the
same timeline read, as the caller. This is event notification, not event-carried state: the
read applies the record's reach, note visibility and field access every time, and a client that
reconnects after missing ten notices reads once and is current.

**"Awaiting reply" is a row, not a query.** Whether a conversation waits for an answer is decided
once per post by the project's `answers(event)` and stored in `ConversationSummary`. A list of a
thousand waiting orders is one indexed read.

**Message events keep a conversation's order on a broker.** `MessageEvent.partition_key()` is the
conversation (`sales.Order:0192…`), not the message, so a Kafka key or a FIFO queue group keeps
every message of one record in the order it was said while spreading records across partitions.

## The flow of one post

```mermaid
sequenceDiagram
    participant Screen
    participant Conversation as EntityConversation
    participant Repo as Repository
    participant Events as ConversationEvents
    participant Channel
    Screen->>Conversation: PostMessage(id, body)
    Conversation->>Repo: record within reach, may(POST)
    Conversation->>Repo: save Message + MessageEvent(POSTED)
    Repo-->>Conversation: committed
    Conversation-->>Screen: MessageAnswer(message, viewer_can)
    Conversation->>Conversation: after commit: notice on the conversation topic
    Repo->>Events: publish_on_commit hands the event on
    Events->>Repo: subscriptions, notifications, deliveries, summary
    Events->>Channel: after commit: send each queued delivery
    Events->>Events: after commit: notice on each recipient's inbox topic
    Screen->>Conversation: /changes says another position: Timeline(after=newest)
```

## Executable example

The example runs in memory: `MemoryRepository` stands in for the database and a `SyncQueue`
hands each committed message event back to the same bus. A deployment maps the same classes to
the SQL tables listed in the [reference](#tables); those tables add the unique keys that make
racing deliveries and webhooks safe.

### The classes a bounded context declares

```python
from dataclasses import dataclass

from sincpro_framework import BoundedContext
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.plugins.conversations import (
    Channel,
    ConversationEvents,
    ConversationList,
    ConversationListing,
    ConversationSummary,
    EntityConversation,
    FollowConversation,
    Inbox,
    MarkConversationRead,
    Message,
    MessageAction,
    MessageAnswer,
    MessageEvent,
    MessageRefused,
    Notification,
    NotificationInbox,
    PostMessage,
    ReadMarker,
    ReceiveMessage,
    ResponseConversations,
    ResponseFollow,
    ResponseInbox,
    ResponseReadMarker,
    ResponseTimeline,
    Subscription,
    SubscriptionReason,
    Timeline,
    find_conversation_problems,
)
from sincpro_framework.plugins.conversations.adapters.in_memory_channel import InMemoryChannel
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import DomainEvent, Entity
from sincpro_framework.ddd.events import DeliverableEventMixin
from sincpro_framework.ddd.repositories import PublishOnCommit
from sincpro_framework.event_driven import Publisher, Subscriber
from sincpro_framework.event_driven.adapters.sync_queue import SyncQueue


@dataclass(kw_only=True)
class SalesEvent(DomainEvent):
    name = "sales.v1.event"


@dataclass(kw_only=True)
class OrderShipped(SalesEvent):
    name = "sales.v1.order_shipped"
    carrier: str = ""


@dataclass
class Order(Entity):
    number: str = ""

    def ship(self, carrier: str) -> None:
        self.record(OrderShipped(carrier=carrier))


@dataclass(kw_only=True)
class SalesMessageEvent(DeliverableEventMixin, MessageEvent):
    name = "sales.v1.message"


@dataclass(kw_only=True)
class SalesMessage(Message):
    event_class = SalesMessageEvent
```

`SalesMessageEvent` is deliverable and carries a versioned wire name, so `publish_on_commit`
hands it on and its consumers never break on a class rename.

### The conversation, its subscriber, the inbox and the list

```python
sales = BoundedContext("sales", log_after_execution=False)
sales.store_context_in(InMemoryContexts())                  # where change notices are told
repository = MemoryRepository(
    publish_on_commit=PublishOnCommit(Publisher(SyncQueue(Subscriber(sales))))
)
sales.add_dependency("repository", repository)
email = InMemoryChannel("email")
STAFF = frozenset({"ana", "luis"})


class ResponseSalesMessage(MessageAnswer[SalesMessage]):
    pass


class ResponseOrderTimeline(ResponseTimeline[SalesMessage, SalesEvent]):
    pass


class CommandPostOrderMessage(PostMessage[Order, ResponseSalesMessage]):
    pass


class CommandReceiveOrderMessage(ReceiveMessage[Order, ResponseSalesMessage]):
    pass


class QueryOrderTimeline(Timeline[Order, ResponseOrderTimeline]):
    pass


class CommandFollowOrder(FollowConversation[Order, ResponseFollow[Subscription]]):
    pass


class CommandReadOrder(MarkConversationRead[Order, ResponseReadMarker[ReadMarker]]):
    pass


class ResponseMyInbox(ResponseInbox[Notification]):
    pass


class QueryMyInbox(Inbox[ResponseMyInbox]):
    pass


class ResponseMyConversations(ResponseConversations[ConversationSummary]):
    pass


class QueryMyConversations(ConversationList[ResponseMyConversations]):
    pass


@sales.feature(
    [
        CommandPostOrderMessage,
        CommandReceiveOrderMessage,
        QueryOrderTimeline,
        CommandFollowOrder,
        CommandReadOrder,
    ]
)
class OrderConversation(EntityConversation[Order]):
    def may(self, action, message, dto) -> bool:
        if action in (MessageAction.POST_INTERNAL, MessageAction.READ_INTERNAL):
            return self.viewer() in STAFF
        if action is MessageAction.RECEIVE:
            return self.viewer() == "whatsapp-webhook"
        return super().may(action, message, dto)


@sales.feature([SalesMessageEvent])
class SalesConversationEvents(ConversationEvents):
    summary_class = ConversationSummary                     # keeps "awaiting reply"
    message_class = SalesMessage

    def answers(self, event) -> bool:
        return event.actor in STAFF

    def receives(self, subscription, event) -> bool:
        return not event.internal or subscription.subscriber in STAFF

    def channels_for(self, subscription, event) -> list[tuple[Channel, str]]:
        return [(email, f"{subscription.subscriber}@example.test")]


@sales.feature([QueryMyInbox])
class MyInbox(NotificationInbox):
    pass


@sales.feature([QueryMyConversations])
class MyConversations(ConversationListing):
    pass


assert find_conversation_problems(sales) == []
```

### A question, its notification and the "awaiting reply" list

The customer María writes from the web portal; Ana follows the order. María's post makes her a
follower (`AUTHOR`), tells Ana in her inbox and by email, and puts the order on the list of
conversations awaiting a reply. A broker that hands the same event on twice changes nothing.

```python
order = Order(number="SO-1042")
repository.save(order)
ANA, LUIS, MARIA = {"user_id": "ana"}, {"user_id": "luis"}, {"user_id": "maria"}

with sales.context(ANA):
    sales(CommandFollowOrder(id=order.id))

with sales.context(MARIA):
    opened = sales(QueryOrderTimeline(id=order.id))
    asked = sales(CommandPostOrderMessage(id=order.id, body="Was my payment received?"))
    assert MessageAction.EDIT in asked.viewer_can               # her own message

with sales.context(ANA):
    inbox = sales(QueryMyInbox())
    assert [one.excerpt for one in inbox.notifications] == ["Was my payment received?"]
    assert inbox.unread == 1 and inbox.topic == "inbox:sales:ana"
    assert [one.address for one in email.sent] == ["ana@example.test"]
    waiting = sales(QueryMyConversations(awaiting_only=True)).conversations
    assert [one.summary.subject_id for one in waiting] == [order.id]

posted = repository.fetch_all(SalesMessageEvent)[0]
sales(posted)                                                # a broker hands it on again
with sales.context(ANA):
    assert sales(QueryMyInbox()).unread == 1                 # told once
    assert [one.address for one in email.sent] == ["ana@example.test"]
    assert sales(QueryMyConversations()).conversations[0].summary.messages == 1
```

### A note, an answer and a screen that reads again

Ana's internal note is visible to staff only and tells nobody outside. Luis's answer clears the
"awaiting reply" flag. María's screen sees that the topic moved and reads again.

```python
with sales.context(ANA):
    sales(CommandPostOrderMessage(id=order.id, body="Bank confirms tomorrow", internal=True))
with sales.context(LUIS):
    sales(CommandPostOrderMessage(id=order.id, body="Yes, it arrived this morning"))

with sales.context(MARIA):
    shown = sales(QueryOrderTimeline(id=order.id))
    said = [one.message.body for one in shown.entries if one.message is not None]
    assert said == ["Yes, it arrived this morning", "Was my payment received?"]
    assert shown.topic == f"conversation:sales.Order:{order.id}"
    assert shown.position != opened.position                   # a notice says: read again
    assert [one.reason for one in sales(QueryMyInbox()).notifications] == [
        SubscriptionReason.AUTHOR
    ]
    try:
        sales(CommandPostOrderMessage(id=order.id, body="psst", internal=True))
        raise AssertionError("a customer never writes internal notes")
    except MessageRefused:
        pass

with sales.context(ANA):
    assert sales(QueryMyConversations(awaiting_only=True)).conversations == []
```

### The record's history and read markers

The timeline merges the record's own events with its messages. A refresh asks only for what is
newer than the entry on screen. Reading the conversation clears its badge.

```python
order.ship("DHL")
repository.save(order)                                       # an event of the order itself

with sales.context(MARIA):
    newer = sales(QueryOrderTimeline(id=order.id, after=shown.entries[0].id))
    assert [one.event.carrier for one in newer.entries] == ["DHL"]
    mine = sales(QueryMyConversations()).conversations[0]
    assert mine.unread and mine.notified == 1
    sales(CommandReadOrder(id=order.id, last_read=shown.entries[0].id))
    assert sales(QueryMyInbox()).unread == 0
```

### Threads and a message a channel brought

A reply under one message opens a thread one level deep. A message that arrives through a
provider's webhook is taken once per `(channel, external_id)` and signed by its author, not by
the webhook.

```python
with sales.context(LUIS):
    root = sales(CommandPostOrderMessage(id=order.id, body="Invoice attached?")).message
    sales(CommandPostOrderMessage(id=order.id, body="Sending it now", thread_id=root.id))
    main = sales(QueryOrderTimeline(id=order.id, include_events=False))
    assert [one.replies for one in main.entries if one.id == root.id] == [1]
    thread = sales(QueryOrderTimeline(id=order.id, thread_id=root.id))
    assert thread.root.id == root.id and len(thread.entries) == 1

with sales.context({"user_id": "whatsapp-webhook"}):
    brought = CommandReceiveOrderMessage(
        id=order.id, channel="whatsapp", external_id="wamid.1", author="maria", body="Thanks!"
    )
    first = sales(brought).message
    again = sales(brought).message                           # the provider retried
    assert first.id == again.id and first.author == "maria"
```

## Operations and their routes

The conversation is served under its record: `@rest.resource("/orders")` on the Feature, or
`@rest.resource("/pedidos", segments={"messages": "mensajes"})` in the project's language.
`python -m sincpro_framework.entrypoints routes app:api` prints the routes as the service serves
them ([REST resources](../entrypoints/resources.md)).

| DTO base | Route | Does |
|---|---|---|
| `Timeline` | `GET /orders/{id}/messages` | A page newest first; `after=` what is newer than an id, oldest first; `thread_id=` one thread's replies; `include_events=False` the messages alone |
| `PostMessage` | `POST /orders/{id}/messages` | A message, a note (`internal`), a reply (`reply_to`, quoted as it is now), a reply in a thread (`thread_id`), with files, cards and mentions |
| `ReceiveMessage` | `POST /orders/{id}/messages/received` | A message a channel brought, once per `(channel, external_id)`, posted by its `author` |
| `EditMessage` | `PATCH /orders/{id}/messages/{message_id}` | A new revision; files left out are discarded |
| `ChangeMessage` | `POST /orders/{id}/messages/{message_id}/{action}` | `delete`, `restore`, `redact`, `pin`, `unpin`; no body |
| `ReactToMessage` | `PUT /orders/{id}/messages/{message_id}/reactions/{emoji}` | An emoji; `{"remove": true}` takes it back |
| `MessageRevisions` | `GET /orders/{id}/messages/{message_id}/revisions` | The message and what it said each time |
| `FollowConversation` | `PUT /orders/{id}/following` | Follow at a `NotificationLevel`, or stop following (`following=false`) |
| `MarkConversationRead` | `PUT /orders/{id}/read` | The caller read up to one message; a marker only moves forward and clears the notifications up to it |
| `Inbox`, `MarkNotificationsRead` | `GET /inbox`, `PUT /inbox/read` | The caller's notifications and the unread badge (`NotificationInbox`) |
| `ConversationList` | `GET /conversations` | The conversations the caller follows, newest activity first, with `unread`, `notified` and `level` (`ConversationListing`) |

`EntityConversation` extends `EntityReads`, so the same Feature also answers the record's
[reads](records.md).

### Messages and their states

Every write answers `MessageAnswer`: the message as the reader sees it and `viewer_can`, the
actions `may` allows that the message's state leaves (a deleted message is restored, not edited;
a pinned one is unpinned). A deleted message is answered with its content left out; restored, it
shows what it said. A redacted message is erased for good: its content, its files (handed to
`discard_attachments`) and the content of its revisions.

Two people who react at once both count. A reaction belongs to the caller, so a save that finds a
newer version of the message reads it again and reacts over it; no conflict reaches either
person.

A message class sets its own limits (`class SalesMessage(Message): body_max = 5000`). The
contract publishes them on what a post and an edit take (`maxLength`, `maxItems`), so a client
checks before it sends; past them, the post is refused with the field named.

<a id="cards"></a>

### Cards: what a message shows besides its text

A message holds text, files and cards (`blocks`). A card is data, stored as it was sent, and a
screen draws it by its `kind`; nothing in the framework runs one. A button that a person presses is
an operation of the project, which is given the button's `id`.

```python
from sincpro_framework.ddd import EntityRef
from sincpro_framework.plugins.conversations.messages import (
    ApprovalBlock,
    ApprovalState,
    BlockAction,
    BlockField,
    BlockStatus,
    CustomBlock,
    RecordBlock,
)

with sales.context(ANA):
    shown = sales(
        CommandPostOrderMessage(
            id=order.id,
            body="May we give the discount?",
            blocks=[
                RecordBlock(
                    title="Order P-12",
                    record=EntityRef.of(order),
                    status=BlockStatus(label="Waiting", tone="warning"),
                    fields=[BlockField(label="Total", value="1,200.00")],
                ),
                ApprovalBlock(
                    title="20 % off",
                    actions=[
                        BlockAction(id="approve", label="Approve"),
                        BlockAction(id="reject", label="Reject", danger=True),
                    ],
                ),
                CustomBlock(type="floor_plan", data={"floor": 3}, fallback="The plan of floor 3"),
            ],
        )
    ).message

assert [one.kind for one in shown.blocks] == ["record", "approval", "custom"]
assert shown.blocks[1].state is ApprovalState.PENDING
```

| Card | What it shows |
|---|---|
| `RecordBlock` | A record: its title, a status, some fields and its buttons. `record` is the `EntityRef` a screen opens it by |
| `FieldsBlock`, `ActionsBlock` | Labels with their values, or buttons, alone |
| `ApprovalBlock` | A decision that is asked for and, once it is taken, by whom and when (`ApprovalState`) |
| `AudioBlock`, `VideoBlock` | A sound or a video that plays in place, from a stored file or an outside `url`. A voice note says its `duration`, its `peaks` and its transcript, written by a person or by the assistant (`TranscriptSource`) |
| `EventBlock` | A meeting: when, where, who, its `EventState` and what the reader answered (`EventResponse`) |
| `LinkBlock` | The preview of a link |
| `TemplateBlock` | A message made from a template of a channel, as WhatsApp's: a `TemplateMedia` it opens with, a body with `{{values}}`, its `TemplateButton`s (`ButtonKind`) or a `TemplateList` of `TemplateSection`s and `TemplateRow`s, and the `answer` the reader chose |
| `CustomBlock` | A card of the project's: `type` names its renderer, and `fallback` is the text wherever nobody draws that type |

A `BlockAction` may be a link instead (`href`) or a toggle (`pressed`), and says how loud it is drawn
(`ActionEmphasis`). They are all in `sincpro_framework.plugins.conversations.messages`.

### The timeline

A page costs four reads, the first page or the thousandth: the record within the caller's reach;
its messages by their index; its events by theirs, each resumed past the cursor as a keyset and
merged by id; and one grouped count of the replies of the page's messages. Message and event ids
are UUID v7 in both tables, so ordering by id is ordering by time and one cursor is one point in
both. Because every read resumes past the cursor through an index, the cost of a page does not
grow with how deep the reader has scrolled; `test_each_page_is_four_reads_and_its_cursor_reaches_the_next`
holds the four reads.

A thread's page holds its replies and answers its `root`. A reply tells the thread's
participants (the root's author, whoever replied, whoever it names) instead of every follower; a
follower at `NOTHING` stays told nothing. The record's summary moves only with the main timeline.

### Live updates

A timeline answers its `topic` and the `position` the topic stood at when it was read; the inbox
answers its own (`inbox:sales:<user>`). The conversation tells its topic once the write
committed: inside a unit of work after its commit and never after a rollback; outside one, at
once. `ConversationEvents` tells each recipient's inbox topic once the notifications committed.
A screen listens on both with one stream and reads again when a position differs:

```text
const live = new EventSource(
  `/changes?topic=${encodeURIComponent(page.topic)}&topic=${encodeURIComponent(inbox.topic)}`,
);
live.addEventListener("notice", (e) => {
  const { topic, position } = JSON.parse(e.data);
  if (topic === page.topic && position !== page.position) readAfter(newest);
  if (topic === inbox.topic && position !== inbox.position) readInbox();
});
```

The stream opens each topic by calling its read as the caller: a record the caller cannot read,
or another person's inbox, answers 404 before any stream opens
([stream changes to clients](../entrypoints/changes.md)).

### Followers, notifications and channels

`ConversationEvents` is the one Feature registered for the context's message event. For each
committed post:

1. The author follows the record (`SubscriptionReason.AUTHOR`), and so do the people it mentions
   (`MENTIONED`), unless they already follow it at any level.
2. Each follower except the actor is told when its `level` lets the post in (`ALL` every post,
   `MENTIONS` only what names them, `NOTHING` nothing) and `receives` admits it.
3. One `Notification` per recipient and event. A recipient told by an earlier delivery of the
   same event keeps the one it has.
4. One `Delivery` per notification and channel that `channels_for` returns, queued, and sent
   through its channel once the notifications committed. The provider's `Receipt` moves it to
   `SENT` or `FAILED`; a channel that raises fails only its own delivery.

`Channel` is one port, `send(OutboundMessage) -> Receipt`, for email, WhatsApp, SMS, push, a
webhook or a language model's prompt. `OutboundMessage.key` is the delivery's id, the same for
every attempt: the idempotency key a provider dedupes a retried send by. Each send claims its
delivery first, so an event handled twice at once, or a resend racing the send, sends once.
Provider receipts only move a delivery forward (`QUEUED` → `SENT` → `DELIVERED` → `READ`).
`ChannelDeliveries` answers the two calls a provider's webhook and a cron make:

```text
class ResponseShopDelivery(ResponseDelivery[Delivery]): pass
class CommandRecordShopDelivery(RecordDelivery[ResponseShopDelivery]): pass
class ResponseShopDeliveries(ResponseDeliveries[Delivery]): pass
class CommandResendShopDeliveries(ResendDeliveries[ResponseShopDeliveries]): pass

@shop.feature([CommandRecordShopDelivery, CommandResendShopDeliveries])
class ShopDeliveries(ChannelDeliveries):
    message_class = ShopMessage

    def channels(self) -> list[Channel]:
        return [self.email, self.whatsapp]

shop(CommandRecordShopDelivery(channel="whatsapp", external_id="wamid.1", status=DeliveryStatus.READ))
shop(CommandResendShopDeliveries(older_than=timedelta(minutes=5)))      # from a cron
```

A receipt names its delivery by our `key` or by the provider's id; one that names neither is not
found (404), and the provider tells it again. A resend hands over at most `limit` (100)
deliveries, never one tried `max_attempts` (5) times, and fails for good the deliveries whose
message is gone or whose channel nobody names.

### Reactions in other bounded contexts

The message event is the public, decoupled API. A search index, a bot, an audit trail or a bridge
to another system is a Feature on the event in its own bounded context; the `Subscriber` hands
each event to every bus that answers it, in process (`SyncQueue`), in a worker or behind a
broker:

```text
@bots.feature([SalesMessageEvent])
class AnswerShipping(Feature):
    def execute(self, dto: SalesMessageEvent) -> None:
        if dto.change == MessageChange.POSTED and "shipping" in dto.body:
            with sales.context({"user_id": "bot"}):
                sales(CommandPostOrderMessage(id=dto.subject_id, body="It ships in 48 hours"))

Repository(database, publish_on_commit=PublishOnCommit(Publisher(SyncQueue(Subscriber(sales, bots)))))
```

Inside the conversation's own bounded context a bus takes one Feature per event, so a reaction
there is a method of `ConversationEvents` overridden with `super()`.

A process that dies between the commit and the hand-off leaves message events without a delivery
stamp. `PublishOnCommit.redeliver(repository, SalesMessageEvent)`, called from a cron, hands them
on again; the fan-out above is idempotent, so the subscriber is ready for it.

### Tenants

Nothing about tenants is built into the conversation. The context's own classes carry the
tenant (`TenantOwnedMixin` on the message, its event, and subclasses of `Subscription`,
`Notification`, `ReadMarker`, `ConversationSummary` and `Delivery`), the tables carry a tenant
column, and [tenancy](identity/tenancy.md) stamps and narrows every row. The Features name those
classes (`message_class`, `subscription_class`, `notification_class`, `summary_class`,
`delivery_class`, `marker_class`). A person who works in two companies reads each company's inbox
apart; another company's caller is answered not found.
[Tenancy recipe test](../../tests/plugins/conversations/test_conversation_tenancy.py)

### Chats

A conversation needs no business record behind it. A `Chat` is a record like any other, so every
operation above works on it; `ChatDirectory[Chat]` adds who takes part and
`ChatConversation[Chat]` reads the chat and the caller's membership once per call.

| `ChatKind` | Who reads | Who writes | Who joins | A member is told |
|---|---|---|---|---|
| `DIRECT` | its two people | its two people | nobody | every post |
| `GROUP` | its members | its members | whom a member adds | every post |
| `CHANNEL` | everybody who reaches it | its members | anyone | what names them |

`OpenChat` (`POST /chats`), `OpenDirectChat` (`POST /chats/direct`, one per pair of people),
`ChangeChatMembers` (`PATCH /chats/{id}/members`), `EditChat` (`PATCH /chats/{id}`) and
`ChatList` (`GET /chats/mine`). Members follow with `SubscriptionReason.MEMBER`; who leaves stays a
`LEFT` row. A private chat is not found for anyone outside it through any read.
`ChatDirectory.may(action, chat, dto)` decides what is done to a chat (`ChatAction`);
`ChatConversation.may(action, message, dto)` decides what is said in it.
[Chat tests](../../tests/plugins/conversations/test_chats.py)

## Reference

### Public classes

| Name | Kind | Purpose |
|---|---|---|
| `Message` | entity | What somebody said about a record: `subject_type` (`bounded_context.Entity`), `subject_id`, `author`, `author_display`, `internal`, `reply_to`, `thread_id`, `channel`, `external_id`, `pinned`, `reactions`, `edited_at`, `deleted_at`, `redacted_at` |
| `MessageEvent` | domain event | One change of one message, with its conversation, thread and actor; `partition_key()` is the conversation |
| `EntityConversation[T]` | Feature | Answers the conversation DTOs and every `EntityReads` DTO of `T` |
| `ConversationEvents` | Feature | The subscriber of the message event: followers, notifications, deliveries, summary |
| `NotificationInbox` | Feature | Answers `Inbox` and `MarkNotificationsRead` for the caller |
| `ConversationListing` | Feature | Answers `ConversationList` |
| `ChannelDeliveries` | Feature | Answers `RecordDelivery` and `ResendDeliveries` |
| `Subscription`, `Notification`, `ReadMarker`, `ConversationSummary`, `Delivery` | entities | Who follows, who was told, how far each person read, each conversation in one row, each send |
| `Channel`, `OutboundMessage`, `Receipt` | port and values | A way out and what it answered |
| `InMemoryChannel` | adapter | `conversations.adapters.in_memory_channel`: keeps what it sends in `sent` |
| `MessageContent`, `Block`, `BodyFormat` | values | What a message says, from `sincpro_framework.plugins.conversations.messages`: text in a format, files, [cards](#cards), mentions |

### Closed sets

| StrEnum | Members |
|---|---|
| `MessageAction` | `POST`, `POST_INTERNAL`, `READ_INTERNAL`, `EDIT`, `DELETE`, `RESTORE`, `REDACT`, `PIN`, `UNPIN`, `REACT`, `RECEIVE` |
| `MessageChange` | `POSTED`, `EDITED`, `DELETED`, `RESTORED`, `REDACTED`, `PINNED`, `UNPINNED`, `REACTION_ADDED`, `REACTION_REMOVED`, `DELIVERY_UPDATED` |
| `NotificationLevel` | `ALL`, `MENTIONS`, `NOTHING` |
| `SubscriptionReason` | `AUTHOR`, `MENTIONED`, `ASSIGNED`, `MANUAL`, `MEMBER`, `LEFT` |
| `DeliveryStatus` | `QUEUED`, `SENT`, `DELIVERED`, `READ`, `FAILED` |
| `EventPayload` | `FULL` (default: events carry text, files and cards), `REFERENCE` (events carry which message changed and its mentions; the subscriber reads the row) |
| `ChatKind` | `DIRECT`, `GROUP`, `CHANNEL` |

### What the project overrides

| On | Method | Default |
|---|---|---|
| `EntityConversation` | `may(action, message, dto)` | Everybody who reads the record may do everything; editing, deleting, restoring and redacting are the author's; `RECEIVE` is nobody's |
| | `actor_display(dto)` | `""`: the name a message is signed with, stored as it was then |
| | `message_fields(dto)` | The fields the project's `PostMessage` adds that its message class also declares |
| | `attachments_of(dto)` | Refuses files: what an upload id means is the project's |
| | `discard_attachments(files, dto)` | Nothing; called for a post not stored, files an edit leaves out, a redaction |
| `ConversationEvents` | `notifies(event)` | A post |
| | `mentioned(event)` | The keys of the post's mentions of a `User` entity |
| | `answers(event)` | `True`: every post answers until the project says who replies |
| | `receives(subscription, event)` | Everybody, except that an internal note tells nobody |
| | `channels_for(subscription, event)` | None: the notification is stored and the inbox shows it |

### Limits and errors

| Item | Value |
|---|---|
| `body_max`, `files_max`, `blocks_max`, `mentions_max` | 100,000 characters, 20, 20, 50 per message class |
| `Timeline.limit` | 50 by default, 1 to 200 |
| Summary memory | The last 32 events taken (`taken`) |
| `MessageRefused` | 403: the caller may not make this write |
| `MessageNotFound` | 404: the message is not there, or it is a note the caller does not read |
| `AggregateNotFound` | 404: the record is outside the caller's reach |

Refusals are told in the caller's language (English and Spanish). `find_conversation_problems(sales)` names, at
startup, a conversation whose `may` is the framework's, a bus with conversations and no
`ConversationEvents`, a message class whose events nobody hears, a message event that is not
deliverable, and a class the repository does not map.

<a id="tables"></a>

### Tables

`sincpro_framework.plugins.conversations.adapters.tables` builds each table for SQLAlchemy:
`message_table`, `message_event_table`, `subscription_table`, `notification_table`,
`read_marker_table`, `summary_table`, `delivery_table` and `chat_table`. One set serves the whole
deployment; each bounded context maps its own message class on the shared message table, and the
row's `extension_type` keeps each context's messages typed as its own.

```text
messages = message_table("messages", metadata)
map_aggregates(registry, {SalesMessage: messages, BillingMessage: messages,
                          Subscription: subscription_table("subscriptions", metadata), ...})
map_events(registry, MessageEvent, message_event_table("message_events", metadata))
```

| Table | Unique key | What it makes safe |
|---|---|---|
| messages | `(subject_type, subject_id, channel, external_id)` when `external_id` is set | Two webhooks that race meet in the database; the second is answered the first message |
| subscriptions | `(subject_type, subject_id, subscriber)` | One follow per person and record |
| notifications | `(recipient, event_id)` | One notification per recipient and event under redelivery |
| deliveries | `(notification_id, channel)` | One send per notification and channel |
| read markers, summaries | `(subject_type, subject_id[, reader])` | One row per record (and reader) |

## What it does not do

- It schedules nothing. `PublishOnCommit.redeliver` and `ResendDeliveries` run when the project's
  cron calls them.
- It sends no digests and batches no notifications: each post tells each recipient once.
- It keeps no presence or typing indicators; an [interaction](interactions.md) carries presence.
- It indexes no message text for search. A search index is a subscriber of the message event.
- A thread is one level deep: a reply is never itself a root.
- It stores no files. `attachments_of` and `discard_attachments` connect the project's
  [object storage](object-storage.md).
- `MemoryRepository` enforces none of the unique keys above: concurrent webhooks and concurrent
  deliveries are safe on the SQL tables, and sequential redeliveries are safe on both.
- A change notice that cannot be told is logged and the stored write stands; a screen that
  reconnects reads its position again.

[Conversations implementation](../../sincpro_framework/plugins/conversations/) ·
[Message content and cards](../../sincpro_framework/plugins/conversations/messages/) ·
[Conversation tests](../../tests/plugins/conversations/) ·
[Reliability tests](../../tests/plugins/conversations/test_conversation_reliability.py) ·
[Channel tests](../../tests/plugins/conversations/test_channels.py)
