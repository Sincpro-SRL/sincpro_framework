# Record conversations

A conversation attaches messages and activity to a business record. `EntityConversation`
provides typed operations for reading the timeline and changing messages. The host defines
the model, membership and policy for reading, posting, editing, reacting and related actions.

## Why attach activity to a record?

A delivery receipt identifies a transport attempt. A reader opening an invoice wants the history of that invoice across attempts and channels. Attaching activity to the record provides a stable subject for that history. Publishing an update to participants introduces a second lifecycle with its own delivery and retry behavior.

Store the messages and message events using the configured mappings. Follow the record's
access policy when deriving timeline visibility. Followers, mentions, unread indicators
and delivery channels describe different pieces of the communication flow. An outbound
channel is a provider, while the messages remain recorded under the ownership of the
conversation.

Separate the write of a message from publication to recipients. A delivery retry must be
able to identify the same message, and a live notice tells a viewer to reread its authorized
timeline. See [events](events.md) and [change notices](../entrypoints/changes.md).

[Conversations implementation](../../sincpro_framework/conversations/) ·
[Shared message vocabulary](../../sincpro_framework/messages/)

## Register timeline and message operations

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
|||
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
the service serves them (REST resources).

| DTO | Does | Role in the contract |
||||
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
||||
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
(a stream of changes). `ConversationEvents` tells the caller's inbox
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
person's inbox: 404 (a stream of changes).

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

## Deliver updates to followers and channels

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
|||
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

## Verify a revision and recover a failed channel send

From the repository root run:

```sh
pytest -q tests/conversations/test_conversations_sql.py -k edit_is_a_revision
pytest -q tests/conversations/test_conversation_reliability.py -k what_failed_is_sent_again
```

The first exercise changes the author's message and reads its history. The second
fails the outbound provider, restores it and resends the outstanding delivery. Inspect
the message ID and delivery record separately: editing changes the message's history,
while retrying changes the progress of delivery to a recipient.
