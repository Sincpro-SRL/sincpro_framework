# Choosing: which piece for which job, and four recipes

Most work is one use case: a Command or a Query, one call, one answer. Some is not — a state
several calls build, a record people talk about, a form that outlives the browser, a run of
steps. This page says which piece fits, then shows four that come together often.

## Which piece

| The job | The piece | Why not the others |
|---|---|---|
| One call that writes or reads, and answers | a `Feature` / `ApplicationService` | — |
| One record edited over several requests, saved when the person says so | `Edit` + `EntityEdits` (drafts in the context) | an `Interaction` is a process, not a record's form |
| A state several calls, devices or people build in any order, one write at a time — a wizard, a checkout, a shared assistant | `Interaction` | a draft has no turns, no timers and no signals; a `Pipeline` runs steps, nobody drives it |
| Steps that run one after another, resumed after a failure | `Pipeline` | nobody calls an interaction's steps for it |
| People talking about a record — messages, notes, files, reactions, who is told | `Message` + `EntityConversation` + `ConversationEvents` | a field on the record moves its version at every word, and has no history of its own |
| A fact other contexts react to | a `DomainEvent` + `Publisher` | a call couples the two |
| A screen that must know when what it shows changed | `ChangeNotice` + `GET /changes` | polling every read costs a query per screen per second; a stream of data duplicates every read's rules |
| Work at a time, or every so often | `Cron` / `Process` | — |

A screen stays a REST client: it reads a snapshot — an interaction's envelope, a timeline page,
an inbox page — and holds it. A notice tells it when to read again; it never carries data
([changes.md](../entrypoints/changes.md)).

## Recipe: support with internal notes

A ticket people talk about: the customer writes, the staff answers, and the staff also writes
notes the customer never sees. The staff's list shows what waits for them.

| Part | What it says |
|---|---|
| `EntityConversation[Ticket]` | `may`: `POST_INTERNAL` and `READ_INTERNAL` for the staff only — `conversations.find_problems(bus)` says so when it is forgotten |
| `ConversationEvents` | `receives`: a note tells only the staff; `answers`: a post answers when the staff wrote it; `summary_class = ConversationSummary` |
| `ConversationListing` | `ConversationList(awaiting_only=True)`: «Por responder», one indexed read |
| the screen | `Timeline` → its `topic` and `position`; `Inbox` → the bell; one `/changes` stream with both topics; read `after` the newest entry when told |

```python
class TicketConversation(EntityConversation[Ticket]):
    def may(self, action, message, dto) -> bool:
        if action in (MessageAction.POST_INTERNAL, MessageAction.READ_INTERNAL):
            return "staff" in (self.context.get("roles") or [])
        return super().may(action, message, dto)


class TicketEvents(ConversationEvents):
    summary_class = ConversationSummary

    def answers(self, event) -> bool:
        return self.directory.is_staff(event.actor)

    def receives(self, subscription, event) -> bool:
        return not event.internal or self.directory.is_staff(subscription.subscriber)
```

## Recipe: a QR payment and its webhook

The cashier shows a QR; the bank pays it and calls a webhook; the cashier's screen turns green.
Nobody refreshes.

| Part | What it says |
|---|---|
| `Interaction[PaymentState]` | started with the sale's id (`start(id=sale_id)`), it asks the bank for the QR and stores it in the state; `expires = timedelta(minutes=10)`; `release` cancels the QR at the bank |
| the webhook | a Feature that checks the bank's signature (`auth`) and calls `QrPayment.signal(bus, MarkPaid(id=…, call_id=<the bank's id>))` — a retried webhook runs once |
| the screen | holds the envelope; listens on `/changes?topic=<envelope.topic>`; reads again when told — `status == "paid"` |
| the sweep | `interaction_sweeps(bus)`: a QR nobody paid is released, and the bank told |

```python
@payments.interaction
class QrPayment(Interaction[PaymentState]):
    expires = timedelta(minutes=10)
    transitions = {"waiting": {"mark_paid"}}

    @payments.interaction.operation
    def start(self, dto: OpenQr) -> str:
        self.state.qr = self.bank.qr(dto.amount, reference=dto.id)
        self.state.status = "waiting"
        return self.state.qr

    @payments.interaction.operation
    def mark_paid(self, dto: MarkPaid) -> None:
        self.state.status = "paid"

    @payments.interaction.operation
    def release(self, dto: ReleaseQr) -> None:
        if self.state.status != "paid":
            self.bank.cancel(self.state.qr)
```

The signal stores a new version; the store tells its topic; the screen on any replica hears it
within the second — at once on Redis or Postgres.

## Recipe: a shared assistant

Three people of one company prepare the month's dues together, each on their own panel, and see
each other's progress.

| Part | What it says |
|---|---|
| `owned_by = Owner.BY_TENANT` | the company's, not one person's |
| a shared id | `start(id="dues-2026-12")`: whoever starts it first opens it, the others join; `OnExpired.RESTART` opens it again past its deadline |
| `concurrency = Concurrency.MERGE` | two people on different fields both win; the same field, the second reads again |
| `heartbeat` / `presence` | who is here, and what they are doing (`activities`) — never moves the version |
| `history = 20` | who changed what, newest first |
| the screens | each listens on the envelope's `topic`; a version another person stored is read again |

## Recipe: a treasury inbox

Treasury answers what sales and billing ask of it, from one list.

| Part | What it says |
|---|---|
| one pair of message tables for the deployment | `subject_type` keeps `sales.Order` and `billing.Invoice` apart in one table; the list is one read |
| `ConversationEvents` per context, `summary_class` the same | each context's posts sum up into the same summary rows |
| `ConversationListing` | `ConversationList(awaiting_only=True)` for the treasury's people |
| the bell | `Inbox` → its `topic`; the list reads again when a notice comes |

Who may read which record stays each context's: the list shows a conversation only for a record
the caller reads, and the timeline opens it within the caller's reach.
