# Conversations: what people say about a record, and chats of their own

People talk about records: a customer asks about an order, the staff leave an internal note on a
payment, a supplier answers by WhatsApp. And people talk with no record at all: a direct message, a
group, a channel. `sincpro_framework.conversations` is both — one messaging core that feeds a
record's chatter, an Odoo Discuss and a Slack-like chat —, opt-in: the core never imports it, and a
context that never names it pays nothing.

```text
PostMessage ──> Message (an entity) ──save──> messages table
                   │ records
                   └─> MessageEvent(change=POSTED) ──> message_events table ──publish──> ConversationEvents
                                                                                         ├─> Subscription (author, mentioned)
                                                                                         ├─> Notification per follower, by level
                                                                                         ├─> Delivery per channel ──after commit──> Channel.send
                                                                                         └─> ConversationSummary («Por responder»)
```

| Term | What it is | As the industry calls it |
|---|---|---|
| `Message` | What somebody said about a record — an entity of its own | Slack, Twilio Conversations, Microsoft Graph `message` |
| `MessageEvent` + `MessageChange` | One change of a message: posted, edited, deleted, restored, redacted, pinned, unpinned, reaction added or removed, delivery updated | Slack's `message` + `subtype` |
| `internal` | A note the record's people outside never read | Zendesk's internal note |
| redaction | Content and its revisions erased for good | Matrix and Zendesk redaction |
| `Subscription` + `SubscriptionReason` | Who follows a record's conversation, and why | GitHub's subscription and notification `reason`; Odoo's followers |
| `NotificationLevel` | How much a follower is told: every post, only what names them, nothing | Slack's and Discord's per-conversation setting |
| `Notification` | One person told one thing | GitHub, Knock, Novu |
| `Delivery` + `Receipt` | One notification through one channel, and what its provider said | Novu's and Knock's message per channel; a delivery receipt |
| `ReadMarker` | How far a person read | Slack's `last_read` |
| `ConversationSummary` + `awaiting_reply` | A record's conversation in one row, and whether it waits for an answer | Zendesk's and Intercom's "awaiting reply", Front's "unreplied" |
| `Channel` | A way out — email, WhatsApp, SMS, push, a prompt | Novu and Knock channels |
| `viewer_can` | What the reader may do with a message now | GitHub's `viewerCan*` |

## 1. A message is an entity, with its own events

A message is not a fact of the record it is about: the record's events say what happened to the
record; a message's events say what happened to the message. Two histories, two tables. Posting
never writes the record, so its version does not move, its `before_save` does not run, and
whoever edits it at the same time never conflicts.

Every change of a message is **one** event class, `MessageEvent`, told apart by its `change`. A
context declares two classes — its message and its event, not one per change. The event is
deliverable, so it is published once its write committed:

```python
from dataclasses import dataclass

from sincpro_framework.conversations import Message, MessageEvent
from sincpro_framework.ddd.events import DeliverableEventMixin


@dataclass(kw_only=True)
class SalesMessageEvent(DeliverableEventMixin, MessageEvent):
    name = "sales.message.v1"


@dataclass(kw_only=True)
class SalesMessage(Message):
    event_class = SalesMessageEvent
    priority: str = ""                      # a field of the context's own: a column of the table
```

### Where they are stored

One pair of tables for the deployment. Each context keeps its own message class — its own event,
the event subscribers hear — and maps it on the same table as the shared one:

```python
from sincpro_framework.conversations.adapters.tables import message_event_table, message_table

messages = message_table("messages", metadata)
map_aggregates(registry, {Message: messages, SalesMessage: messages, BillingMessage: messages})
map_events(registry, MessageEvent, message_event_table("message_events", metadata))
```

One `map_events(registry, MessageEvent, …)` holds every context's event, told apart by its
`name` — no mapping per event class. The conversation reads and writes through the dependency
named `repository`, the record's too.

Each row stores its class in `extension_type`: `SalesMessage`'s conversation reads only sales
messages, typed, and a lookup by id never answers another context's. A read of `Message` answers
every context's, each as its own class — the treasury inbox, «Por responder» across sales and
billing. A field of a context's own is a column of the shared table (`message_table("messages",
metadata, Column("priority", Text))`), empty for the others.

| Table | Rows | Read by |
|---|---|---|
| `message_table` | one per message, as its changes left it | a timeline page: `(subject_type, subject_id, id)` |
| `message_event_table` | one per change | revisions: `(entity_id, id)`; a subscriber: `(subject_type, subject_id, id)` |

`subject_type` is `bounded_context.Entity` (`sales.Order`), so one shared table never mixes two
contexts' `Order`. A context that runs as its own service, on its own database, keeps its own
pair — its messages are its own as its records are.

### Moving to one table

A deployment that kept one table per context, or a shared table whose rows were saved before each
context had a class of its own, moves in one migration step. The rows already stored take their
context's class; nothing is read into Python, and running it again copies nothing twice:

```python
from sincpro_framework.conversations.adapters.one_table import fold_messages, type_messages


def upgrade() -> None:                                         # a step of the timeline
    connection = op.get_bind()
    fold_messages(connection, "sales_messages", "messages", SalesMessage,
                  "sales_message_events", "message_events")    # a context's own tables
    type_messages(connection, "messages", {"billing": BillingMessage})   # untyped shared rows
```

The old tables are left as they were: dropping them is a later step, once the reads are checked.

## 2. The use cases

The DTO bases, one Feature. Which classes are read is what the responses name — nothing else is
declared:

```python
class ResponseSalesMessage(MessageAnswer[SalesMessage]): pass
class ResponseOrderTimeline(ResponseTimeline[SalesMessage, SalesEvent]): pass    # with the record's history
                                                       # [SalesMessage, None]: a record with no events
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
@rest.resource("/orders")                                 # served under its record
class OrderConversation(EntityConversation[Order]):
    def may(self, action, message, dto) -> bool:
        if action in (MessageAction.POST_INTERNAL, MessageAction.READ_INTERNAL):
            return "staff" in (self.context.get("roles") or [])
        return super().may(action, message, dto)
```

**Over REST** the conversation lives under its record, at the base the project writes:

| Operation | Route |
|---|---|
| `Timeline` | `GET /orders/{id}/messages` |
| `PostMessage` | `POST /orders/{id}/messages` |
| `EditMessage` | `PATCH /orders/{id}/messages/{message_id}` |
| `ChangeMessage` | `POST /orders/{id}/messages/{message_id}/{action}` — `delete`, `restore`, `redact`, `pin`, `unpin`; no body |
| `ReactToMessage` | `PUT /orders/{id}/messages/{message_id}/reactions/{emoji}` — `{"remove": true}` takes it away |
| `MessageRevisions` | `GET /orders/{id}/messages/{message_id}/revisions` |
| `FollowConversation` | `PUT /orders/{id}/following` |
| `MarkConversationRead` | `PUT /orders/{id}/read` |

In the project's language: `@rest.resource("/pedidos", segments={"messages": "mensajes"})` serves
`/pedidos/{id}/mensajes`. `python -m sincpro_framework.entrypoints routes app:api` prints them as
the service serves them ([REST resources](../entrypoints/resources.md)).

| DTO | Does | Role in the contract |
|---|---|---|
| `PostMessage` | a message, a note (`internal`), a reply (`reply_to`, quoted as it is now), a reply in a thread (`thread_id`), with files, cards and mentions | `post_message` |
| `ReceiveMessage` | a message a channel brought — once per `(channel, external_id)`, posted by its `author` | `receive_message` |
| `EditMessage` | a new revision; files left out are discarded | `edit_message` |
| `ChangeMessage` | `action`: delete, restore, redact, pin, unpin | `change_message` |
| `ReactToMessage` | an emoji, or `remove=True` to take it back | `react_to_message` |
| `Timeline` | a page newest first; `include_events=False` for the messages alone; `after=` what is newer than an id, oldest first; `thread_id=` one thread's replies | `timeline` |
| `MessageRevisions` | the message and what it said each time | `message_revisions` |
| `FollowConversation` | the caller follows the conversation at a `level` — `ALL`, `MENTIONS`, `NOTHING` —, or stops following (`following=False`) | `follow` |
| `MarkConversationRead` | the caller read it up to one message — a marker only moves forward —, and their notifications of it up to there | `mark_read` |

Every write answers `MessageAnswer`: the message as the reader sees it, and `viewer_can` — the
actions `may` allows that its state leaves (a deleted message is restored, not edited; a pinned
one unpinned). A screen draws its buttons from it and never re-derives the rules.

A deleted message is answered with its content left out; restored, it says what it said. A
redacted one is erased for good: its content, its files (handed to `discard_attachments`), and
the content of its revisions.

Two people who react at once both count: a reaction is the caller's own, so a save that finds a
newer version of the message reads it again and reacts over it — no conflict reaches either.

**Limits.** A message holds at most `body_max` characters (100 000), `files_max` files (20),
`blocks_max` cards and `mentions_max` mentions; a message class of the project's says its own
(`class SalesMessage(Message): body_max = 5000`). The contract publishes them on what a post and
an edit take — `maxLength`, `maxItems` —, so a client checks before it sends; past them, the post
is refused with the field named.

### The timeline

```python
page = sales(QueryOrderTimeline(id=order.id))                       # the newest fifty
older = sales(QueryOrderTimeline(id=order.id, cursor=page.cursor))  # the fifty before
```

Each entry is a message (with its `viewer_can` and how many `replies` its thread has) or one of
the record's events. A page is **four reads**, the first page or the thousandth: the record,
within the caller's reach — who cannot read it neither reads nor writes what is said about it,
whatever filter hides it (a tenant's, a record rule's) —; its messages by their index; its events
by theirs, each resumed past the cursor as a keyset, then merged by id — ids are UUID v7 in both
tables, so ordering by id is ordering by time, and the cursor (the last id answered) is one point
in both —; and one grouped count of the replies of the page's messages. A note the caller does
not read is left out by the database, never after the page is cut.

Measured on Postgres, one record with 100,000 messages (and 50,000 of another record in the same
table) and 5,000 events of its own, pages of 50 walked by their cursor:

| Page | Statements | Time |
|---|---|---|
| 2nd | 3 | 13 ms |
| 100th | 3 | 10 ms |
| 1000th | 3 | 8 ms |
| `after=` (a refresh) | 3 | 8 ms |

The same for a reader who does not see notes; the first call of a process adds its warm-up.

**What is new.** `after=` answers what is newer than an id the screen shows, oldest first — a
screen that refreshes asks only for what it lacks. **Live:** a timeline answers its `topic`
(`conversation:sales.Order:<id>`) and the `position` it stood at when read. The conversation
tells that topic itself once the write committed — inside a unit of work, after its commit and
never after a rollback; outside one, at once —, on the channel named where the context is saved
([a stream of changes](../entrypoints/changes.md)). `ConversationEvents` tells the caller's inbox
(`inbox:sales:<user>`) each notification it makes. A screen listens on both with one stream and
reads `after` the
newest entry it shows when a notice says another position:

```ts
const live = new EventSource(
  `/changes?topic=${encodeURIComponent(page.topic)}&topic=${encodeURIComponent(inbox.topic)}`,
);
live.addEventListener("notice", (e) => {
  const { topic, position } = JSON.parse(e.data);
  if (topic === page.topic && position !== page.position) readAfter(newest);
  if (topic === inbox.topic && position !== inbox.position) readInbox();
});
```

Each topic is opened by its read as the caller — a record the caller cannot read, another
person's inbox: 404 ([a stream of changes](../entrypoints/changes.md)).

Followers, notifications and the inbox are the message's events reaching `ConversationEvents`
once committed: the message class names its own event (`event_class = SalesMessageEvent`), the
event is `DeliverableEventMixin`, and the context's repository publishes on commit to a publisher
whose subscriber is the bus (`Repository(database, publish_on_commit=PublishOnCommit(publisher))`
publishes every deliverable event; `entities=` and `when=` only narrow) — in the
same process, a `SyncQueue`.

```python
@dataclass(kw_only=True)
class SalesMessageEvent(DeliverableEventMixin, MessageEvent):
    name = "sales.message.v1"

@dataclass(kw_only=True)
class SalesMessage(Message):
    event_class = SalesMessageEvent

@sales.feature([SalesMessageEvent])
class SalesConversationEvents(ConversationEvents):
    message_class = SalesMessage
```

### Threads

A reply can open a side conversation under one message, one level deep — Slack's and Discord's
threads:

```python
root = sales(CommandPostOrderMessage(id=order.id, body="¿Factura?")).message
sales(CommandPostOrderMessage(id=order.id, body="Hoy", thread_id=root.id))      # a reply in its thread

page = sales(QueryOrderTimeline(id=order.id))                  # the main timeline: root.replies == 1
thread = sales(QueryOrderTimeline(id=order.id, thread_id=root.id))   # its replies, and thread.root
```

The main timeline holds what was said in it, each message with how many replies it has; a
thread's page holds its replies and answers its `root`. A reply tells the thread's participants —
the root's author, whoever replied, whoever it names — instead of every follower (one told
`NOTHING` stays told nothing), and the record's summary moves only with the main timeline. A
reply is never itself a root.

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
is not found, not refused —, told in the caller's language (`lang`, else `Accept-Language`;
English and Spanish).

`conversations.find_problems(bus)`, at startup, names what will hurt: a conversation whose `may`
is the framework's (whoever reads the record writes and reads its internal notes), conversations
with no `ConversationEvents` (nobody followed, nobody told, no stream hears a change), a message
class whose events no `ConversationEvents` hears (its `event_class` left as `MessageEvent`), a
message event that is not deliverable (`publish_on_commit` never hands it on), a class the
conversations keep that the repository does not read (a table not mapped).

### A service that isolates tenants

Nothing about tenants is baked in: the context's own classes carry the tenant, the tables a tenant
column, and tenancy does the rest — each message, follower, notification, delivery, read marker
and summary is stamped with the tenant it was written in (the subscriber's rows with the tenant of
the event's context), and every read narrowed to it:

```python
@dataclass(kw_only=True)
class DeskMessageEvent(TenantOwnedMixin, DeliverableEventMixin, MessageEvent):
    name = "desk.message.v1"

@dataclass(kw_only=True)
class DeskMessage(TenantOwnedMixin, Message):
    event_class = DeskMessageEvent

@dataclass(kw_only=True)
class DeskNotification(TenantOwnedMixin, Notification): pass        # and Subscription, ReadMarker,
                                                                    # ConversationSummary, Delivery

map_aggregates(registry, {DeskMessage: message_table("messages", metadata, *tenant_columns()), …})
for partitioned in (DeskMessage, DeskMessageEvent, DeskNotification, …):
    tenancy.discriminator(partitioned)
tenancy.on(desk)
```

The Features name them — `notification_class`, `subscription_class`, `summary_class`,
`marker_class`, `delivery_class`, `message_class` —, and an event reaches its subscriber in the
context it was written in (in process, `publish_on_commit`; on a broker,
`QueueOptions(trust_context=True)`). One person who works in two companies reads each company's
inbox and list apart; another company's caller is answered not found, reading or writing. The
whole recipe runs in `tests/conversations/test_conversation_tenancy.py`.

## 4. Event-driven: followers, notifications, channels

Telling people is the subscriber of the messages' events — after the commit (`publish_on_commit`),
in the same process or a worker —, never part of the write: posting is never slower nor refused
because somebody is to be told. A bus takes one Feature per event, so `ConversationEvents` does
every reaction: followers, notifications, channels and — with a `summary_class` — each record's
summary.

```python
@sales.feature([SalesMessageEvent])
class SalesConversationEvents(ConversationEvents):
    summary_class = ConversationSummary                    # «Por responder»; none kept without it

    def answers(self, event) -> bool:
        return self.directory.is_staff(event.actor)

    def receives(self, subscription, event) -> bool:
        return not event.internal or self.directory.is_staff(subscription.subscriber)

    def channels_for(self, subscription, event) -> list[tuple[Channel, str]]:
        email = self.directory.email_of(subscription.subscriber)
        return [(self.email, email)] if email else []
```

1. A post makes its author a follower (`SubscriptionReason.AUTHOR`), and the people it mentions
   (`SubscriptionReason.MENTIONED`) — unless they follow it already, whatever their level.
2. Who is told: each follower but the one who did it whose `level` lets the post in — `ALL`
   every post, `MENTIONS` only one that names them, `NOTHING` nothing — and that `receives` it.
3. One `Notification` per recipient and event: a broker delivers at least once, so a recipient
   told by an earlier delivery keeps the one it has, and the others get theirs.
4. One `Delivery` per notification and channel `channels_for` gives, queued — and sent through
   its channel **once the notifications committed**, never before: what its provider answers
   (`Receipt`) moves it to `SENT` or `FAILED`. A channel that raises fails its own delivery and
   never the others'. A redelivery of the event sends only what is still queued.

| Hook | Default |
|---|---|
| `notifies(event)` | a post |
| `mentioned(event)` | the keys of the post's mentions of a `User` entity |
| `answers(event)` | `True` — every post answers, so nothing waits until the project says who replies |
| `receives(subscription, event)` | everybody, but an internal note tells nobody until the project says who reads notes |
| `channels_for(subscription, event)` | none: the notification is stored, the inbox shows it — and the deliveries table is never touched |

**«Por responder».** With a `summary_class`, each record's conversation is one row —
`ConversationSummary`: how many messages, the last one, its author and excerpt, and
`awaiting_reply` with `awaiting_since`: the last post did not answer (`answers`), and nothing
answered since. A back office counts and filters them as any entity, with its own `Search`
(`awaiting_reply` per `subject_type`, the oldest `awaiting_since` first). Notes change nothing.
Each summary keeps the last events it took (`taken`, the last 32), so an event delivered again
changes nothing, and one that arrives late — after a newer one — is counted without moving the
last message.

**The caller's conversations.** `ConversationListing` answers `ConversationList`: the summaries
of exactly the conversations the caller follows, newest activity first, each with `unread` (its
last message past their read marker), `notified` (their unread notifications in it — the badge)
and their `level`; `awaiting_only=True` for the ones waiting for an answer. Reading a
conversation (`MarkConversationRead`) clears its badge.

```python
class ResponseMyConversations(ResponseConversations[ConversationSummary]): pass
class QueryMyConversations(ConversationList[ResponseMyConversations]): pass

@sales.feature([QueryMyConversations])
class MyConversations(ConversationListing): pass
```

**The inbox.** `NotificationInbox` answers `Inbox` (a keyset page newest first and the `unread`
badge) and `MarkNotificationsRead` (some ids, or every unread one); `ConversationListing`
answers `ConversationList`. Each is the caller's own resource:

```python
class ResponseMyInbox(ResponseInbox[Notification]): pass
class QueryMyInbox(Inbox[ResponseMyInbox]): pass
class CommandReadMyNotifications(MarkNotificationsRead[ResponseNotificationsRead]): pass


@sales.feature([QueryMyInbox, CommandReadMyNotifications])
@rest.resource("/inbox")                                  # GET /inbox · PUT /inbox/read
class MyInbox(NotificationInbox): pass
```

`@rest.resource("/conversations")` on a `ConversationListing` serves `GET /conversations`.

**Channels.** `Channel` is one port — `send(OutboundMessage) -> Receipt` — that a provider
implements: email, WhatsApp, SMS, push, a webhook, a language model's prompt. What it sends is
what any message says (`sincpro_framework.messages`): text in a format, files, cards — a WhatsApp
template is a `TemplateBlock`. `OutboundMessage.key` is the delivery's id, the same for every
attempt: the idempotency key a provider that takes one dedupes a retried send by.
`conversations.adapters.in_memory_channel.InMemoryChannel` keeps what it sends.

**Each send is a row** (`Delivery`, `delivery_table`): queued with its notification, sent once it
committed — **claimed first**: read again and its attempt counted, so an event handled twice at
once, or a resend racing the send, sends once —, and moved by what the provider says. What a send
of ours answers stands (`Delivery.sent`, the provider's id of that send replacing an earlier
one's); what the provider tells later only moves it forward (`QUEUED` → `SENT` → `DELIVERED` →
`READ`), and a late `sent` never brings back a delivery that failed. `ChannelDeliveries` answers
the two calls a provider and a cron make:

```python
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
shop(CommandRecordShopDelivery(channel="email", key=delivery_id, status=DeliveryStatus.DELIVERED))
shop(CommandResendShopDeliveries(older_than=timedelta(minutes=5)))   # a cron: what stayed queued or failed
```

A receipt names its delivery by our `key` — the `OutboundMessage.key` the send handed over, when
the provider echoes it back — or by the provider's id; one that names none is not found (404), so
the provider tells it again once the send that it answers saved its id. A resend hands over at most
`limit`, never one tried `max_attempts` times (5), and fails for good the deliveries whose message
is gone, deleted or erased, or whose channel nobody names.

The tables — one of each for the deployment, as the messages: `subscription_table`,
`notification_table`, `delivery_table` (once a channel is named), `read_marker_table`,
`summary_table` —
`map_aggregates(registry, {Subscription: subscription_table("subscriptions", metadata), …})` —,
the framework's `Subscription`, `Notification`, `ReadMarker` and `ConversationSummary`, or a
subclass per context named by the Features (`subscription_class`, `notification_class`,
`summary_class`, `marker_class`) and the responses (`ResponseFollow[...]`,
`ResponseReadMarker[...]`, `ResponseInbox[...]`, `ResponseConversations[...]`).

**What the events carry.** By default a message's events carry what it says, so a subscriber in
another process tells it without reading the database. `event_payload = EventPayload.REFERENCE`
on the message class keeps text, files and cards out of them — a broker or a log never holds
them —; the subscriber reads the message's row (`message_class`) to tell it. Mentions stay: who
is to be told is not content.

**Delivered, even after a crash.** For the events to reach a broker, the context's message event
is deliverable, with a versioned name:

```python
@dataclass(kw_only=True)
class SalesMessageEvent(DeliverableEventMixin, MessageEvent):
    name = "sales.message.v1"
```

`publish_on_commit` hands each on once the write committed and stamps it delivered. A process
that dies between the commit and the hand-off leaves rows with no stamp:
`PublishOnCommit.redeliver(repository, SalesMessageEvent)`, from a cron, hands them on again —
oldest first, younger than `older_than` left alone. The subscriber is ready for it: a
notification is one per recipient and event, a summary takes an event once.

**In the order it was said.** A message event's `partition_key()` is its conversation
(`sales.Order:0192…`), not the message: Kafka's key (`keyed_by_partition`) and a FIFO SQS
queue's group keep every message of one record in order, and spread records across partitions.

### Channels in: what a provider brings

A reply that arrives through a channel — a WhatsApp answer, an email — is one call, made by the
project's webhook once it read the provider's payload:

```python
class CommandReceiveOrderMessage(ReceiveMessage[Order, ResponseSalesMessage]): pass

sales(CommandReceiveOrderMessage(id=order.id, channel="whatsapp", external_id="wamid.1",
                                 author="contact:7", author_display="María", body="¡Gracias!"))
```

It is taken once per `(channel, external_id)` — the table holds that pair unique per
conversation, so two webhooks that race meet in the database and the second is answered the
message the first brought. It is posted by its `author` — the event's actor is who said it, not
the webhook —, so she is never told her own message and a customer's message waits for an answer.

**Nobody brings a message unless the project says who.** A received message is signed with the
author the call names, so `may(MessageAction.RECEIVE, …)` is `False` until the project grants it
to its webhook's identity — never to the people who talk there:

```python
def may(self, action, message, dto) -> bool:
    if action is MessageAction.RECEIVE:
        return self.viewer() == "whatsapp-webhook"
    return super().may(action, message, dto)
```

Files go through `attachments_of`, as a post's; a retried webhook's files are discarded but the
ones the message already holds. Over REST: `POST /orders/{id}/messages/received`.

**A WhatsApp service, end to end.** The customer follows the record — a subscription whose
subscriber is a contact —, `channels_for` reaches contacts on WhatsApp, the staff write in the
application: each post goes out as a delivery once committed; what she answers comes back through
`ReceiveMessage`; the provider's receipts move each delivery (`RecordDelivery`); a cron resends
what never went out (`ResendDeliveries`). `tests/conversations/test_channels.py` runs it.

### More reactions: handlers on the message event

The message event is the decoupled API. Every change of every message is one `MessageEvent` —
posted, edited, deleted, redacted, pinned, reacted to, delivered — with its conversation
(`subject_type`, `subject_id`), its thread and who did it. `ConversationEvents` is one subscriber
of it; any bounded context adds its own, and the `Subscriber` hands each event to every bus that
answers it — in process (`SyncQueue`), in a worker (`BackgroundQueue`) or behind a broker, the
same code:

```python
@bots.feature([SalesMessageEvent])
class AnswerShipping(Feature):                       # a bot, in a bounded context of its own
    def execute(self, dto: SalesMessageEvent) -> None:
        if dto.change == MessageChange.POSTED and "envío" in dto.body:
            with sales.context({"user_id": "bot"}):
                sales(CommandPostOrderMessage(id=dto.subject_id, body="Tarda 48 horas"))


publisher = Publisher(SyncQueue(Subscriber(sales, bots, search)))
Repository(database, publish_on_commit=PublishOnCommit(publisher))
```

A search index, a language model that drafts answers, a bridge to another system, an audit: each
is a Feature on the message event, never a change to the conversation. Within the conversation's
own bounded context a bus takes one Feature per event, so a reaction there is a method of
`ConversationEvents` overridden with `super()`.

## 5. Chats: conversations of their own

A conversation needs no record behind it: a direct message between two people, a private group,
an open channel — Discuss's and Slack's. A `Chat` is a record like any other, so everything above
works on it unchanged — post, edit, react, pin, redact, revisions, files, the timeline, the live
topic, deliveries, inbox —; what it adds is who takes part.

| `ChatKind` | Who reads | Who writes | Who joins | A member is told |
|---|---|---|---|---|
| `DIRECT` | its two people | its two people | nobody: two people have one | every post |
| `GROUP` | its members | its members | whom a member adds | every post |
| `CHANNEL` | everybody who reaches it | its members | anyone | what names them |

```python
from sincpro_framework.conversations import Chat, ChatConversation, ChatDirectory
from sincpro_framework.conversations.adapters.tables import chat_table

map_aggregates(registry, {Chat: chat_table("chats", metadata)})

class ResponseChat(ChatAnswer[Chat]): pass
class CommandOpenChat(OpenChat[Chat, ResponseChat]): pass
class CommandOpenDirectChat(OpenDirectChat[Chat, ResponseChat]): pass
class CommandChangeChatMembers(ChangeChatMembers[Chat, ResponseChat]): pass
class CommandEditChat(EditChat[Chat, ResponseChat]): pass
class ResponseMyChats(ResponseChats[Chat, ConversationSummary]): pass
class QueryMyChats(ChatList[Chat, ResponseMyChats]): pass


@chat.feature([CommandOpenChat, CommandOpenDirectChat, CommandChangeChatMembers,
               CommandEditChat, QueryMyChats])
@rest.resource("/chats")
class Chats(ChatDirectory[Chat]): pass


class CommandPostChatMessage(PostMessage[Chat, ResponseChatMessage]): pass
class QueryChatTimeline(Timeline[Chat, ResponseChatTimeline]): pass      # …every conversation DTO


@chat.feature([CommandPostChatMessage, QueryChatTimeline, …])
@rest.resource("/chats")
class ChatMessages(ChatConversation[Chat]): pass
```

| Operation | Route | Does |
|---|---|---|
| `OpenChat` | `POST /chats` | a group or a channel, opened with its first members |
| `OpenDirectChat` | `POST /chats/direct` | the caller's direct chat with `person`, opened once — two people have one, whoever opens it |
| `ChangeChatMembers` | `PATCH /chats/{id}/members` | `add`, `remove`; the caller in `add` joins, in `remove` leaves |
| `EditChat` | `PATCH /chats/{id}` | `name`, `topic`, `archived` |
| `ChatList` | `GET /chats/mine` | the caller's chats, newest activity first — `kind=` one kind |
| `Search[Chat, …]`, `Get[Chat, …]` | `GET /chats`, `GET /chats/{id}` | the chat entity's own reads, within what the caller sees: their chats and the channels |
| the conversation's | `GET /chats/{id}/messages`, `POST /chats/{id}/messages`, … | as a record's |

**Members are followers** (`SubscriptionReason.MEMBER`) at the kind's level — every post in a
direct or a group chat, what names them in a channel —, each member free to choose another
(`FollowConversation(level=…)`, a member's only). Who leaves stays a row (`LEFT`, told nothing),
so a conversation is known as a chat even once everybody left it: in a chat, posting and naming
somebody make nobody a follower, and naming who is not a member never lets them in.

**For anyone else a private chat does not exist.** `ChatConversation` and every operation of
`ChatDirectory` read the chat within reach and the caller's membership once per call: a direct
or a group chat they are not in is not found — they never learn it exists, nor who is in it —;
an open channel is read by everybody and written by its members; an archived chat is read and
never written; a chat holds no internal notes and takes no received message unless the project
grants `RECEIVE`. Chats are read through `ChatList` and their conversations, never through a
`Get` or a `Search` of the entity unfiltered: `ChatDirectory` answers the entity's reads (`Get`,
`GetMany`, `Search`, `LiteralSearch`) within what the caller sees — their chats and the channels
(`VisibleChats`, a data filter applied to those reads) —, so a private chat is not found for
anyone else through any read, and a client's generated chat entity has the `search` it needs.

**One direct chat per two people** — the pair's key is unique (`direct_key`, each person's id
encoded). A service whose people's ids repeat in each tenant makes it the tenant's:
`chat_table("chats", metadata, *tenant_columns(), direct_unique=("tenant_id", "direct_key"))`.

**Two permission questions.** `ChatDirectory.may(action: ChatAction, chat, dto)` — what is done to
a chat: a member adds people, renames and leaves; anyone joins a channel; the one who opened it
removes people and archives it; a direct chat's people never change. `ChatConversation.may(action,
message, dto)` — what is said in it. Each answers `viewer_can` for the screen, and each is the
project's to override.

**The list.** `ChatList` answers the caller's chats, newest activity first — a chat with no message
yet by when it was opened —, each with its summary, `unread`, `notified` (the badge: every post of
a direct or group chat, the mentions of a channel) and the caller's `level`. A page is one read of
the caller's memberships, one of those chats, one of their summaries, one of their read markers
and one grouped count of their notifications. `ConversationEvents` with `summary_class` keeps the
summaries; without it, chats are listed by when they were opened.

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

**«Por responder» is a row, not a query.** Whether a conversation waits for an answer is decided
once per post, by the project's rule, and stored: a list of a thousand waiting records is one
indexed read, never a scan of their messages.

**Live by a notice, then a read.** What changed is told — a topic and a position, after the
message committed —, never sent: the screen reads `after` what it shows, through the timeline, as
the caller. Every replica that shares the context's store hears it.

**Telling is downstream.** Notifications, subscriptions and channels react to the messages'
events. A broker that is down, a provider that fails, a follower with no email: none of them
touch the write of the message.

Code: `sincpro_framework/conversations` — `domain/` (message, events, subscriptions, channel
port, summary), `services/` (posting, changing, timeline, revisions, notifying, reading,
summaries), `adapters/` (tables, in-memory channel), `entrypoint/` (the DTO bases,
`EntityConversation`, `ConversationEvents`, `NotificationInbox`, `ConversationListing`). Tests: `tests/conversations/`.
