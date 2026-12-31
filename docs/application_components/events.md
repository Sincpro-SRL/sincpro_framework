# Domain events and reliable delivery

A domain event records a business fact: an invoice was paid, a ticket was sold, a stock count
closed. This page explains how a fact recorded by an aggregate leaves its bounded context and
reaches the contexts that depend on it, without being announced before it is true and without
being lost after it is true. The consumer side of the same story is the
[queue entrypoint](../entrypoints/queue.md).

## The problem: the payment accounting never booked

Billing records a card payment against invoice F-1. Accounting must book the same payment in
the ledger. The two contexts run as separate services and talk through a broker.

Billing has two writes to make: the invoice row in its database and the message on the broker.
No transaction covers both. Every ordering fails in its own way:

- **Publish, then commit.** The message leaves, the commit fails on a constraint, and accounting
  books a payment that never happened.
- **Commit, then publish.** The commit succeeds and a deployment stops the process before the
  publish. The payment exists and accounting never hears of it. Nothing errors; the ledger is
  short.
- **Commit, publish, then record that it was published.** The broker accepts the message and the
  process stops before it notes the success. A recovery sends the message again, and accounting
  books the payment twice unless it recognises the copy.

This is the *dual-write problem*. It surfaces as reconciliation tickets weeks later, not as a
stack trace. The component on this page closes the first two gaps by construction and turns the
third into a copy that the consumer discards by the event's identity.

## The engineering concept

A **domain event** is a named fact in the past tense that the domain records when its state
changes ([Fowler, *Domain Event*](https://martinfowler.com/eaaDev/DomainEvent.html)). Evans and
Vernon call the events other contexts depend on the context's *published language*.

Making the fact reach another service reliably combines three patterns:

| Pattern | What it guarantees |
|---|---|
| [Transactional Outbox](https://microservices.io/patterns/data/transactional-outbox.html) | The message is written in the same database transaction as the business change, so it exists if and only if the change committed |
| [Guaranteed Delivery](https://www.enterpriseintegrationpatterns.com/patterns/messaging/GuaranteedMessaging.html) (Hohpe & Woolf) | The message is persisted until it is handed on, so a crash does not lose it |
| [Idempotent Consumer](https://microservices.io/patterns/communication-style/idempotent-consumer.html) / [Idempotent Receiver](https://www.enterpriseintegrationpatterns.com/patterns/messaging/IdempotentReceiver.html) | The receiver recognises a message it already processed and does not apply it twice |

Together they give **at-least-once delivery with deduplication**, which is what "exactly once"
means in practice between two systems:

| Semantics | What happens on a failure | Where it fits |
|---|---|---|
| At most once | The message is sent once and lost if anything fails | Metrics, presence, notices the next read corrects |
| At least once | The message is retried until acknowledged; copies arrive | Every business fact, with a deduplicating consumer |
| Exactly once | One effect per message | Inside one transactional boundary only: [Kafka transactions](https://kafka.apache.org/documentation/#semantics) between Kafka topics, or an inbox committed with the consumer's own writes |

## How the industry solves it, and the alternatives

| Approach | How it works | Trade-off |
|---|---|---|
| Publish after commit only (Django [`transaction.on_commit`](https://docs.djangoproject.com/en/stable/topics/db/transactions/), Spring [`@TransactionalEventListener`](https://docs.spring.io/spring-framework/reference/data-access/transaction/event.html)) | A callback publishes once the transaction commits | Never announces a rolled-back fact; loses the message when the process stops between the commit and the callback |
| Outbox table with a [polling publisher](https://microservices.io/patterns/data/polling-publisher.html) | The write inserts into an outbox table; a relay process polls it and publishes | Durable; every message waits for the next poll, and the relay is one more process to deploy, scale and watch |
| Outbox with [transaction log tailing](https://microservices.io/patterns/data/transaction-log-tailing.html) ([Debezium outbox event router](https://debezium.io/documentation/reference/stable/transformations/outbox-event-router.html)) | Change data capture reads the database log and publishes the outbox rows | Low latency and durable; requires a CDC platform (Kafka Connect, replication slots) beside the database |
| Event log as the source (Kafka, EventStoreDB) | The event is the write; each reader tracks a checkpoint | Natural for event sourcing; every reader manages its position, and current state becomes a projection |

## How Sincpro does it, where it differs, and why

<a id="record-and-publish"></a>

### Record and publish

Sincpro publishes **on commit**, keeps the **event row as the durable record**, and runs a
**redelivery sweep** only for rows that lack a delivery stamp. It is an outbox whose fast path
does not wait for a poller.

1. **The aggregate records the fact.** `Entity.record(event)` stamps the event with the record's
   type, identity and display, the acting user, and the execution's correlation and causation.
   The aggregate never publishes: a domain layer that published would announce facts a rollback
   then undoes.
2. **The event is an entity, stored with the change.** The bounded context maps its base event
   class to one table (`template_table.event_table` and `map_events`, see the
   [persistence guide](../core/persistence/guide.md)). `save(aggregate)` writes the aggregate and
   the events it recorded in the same transaction. The event row is the outbox entry; no second
   table repeats the envelope.
3. **The repository hands the events on after the commit.** `publish_on_commit=` on `Repository`
   or `MemoryRepository` registers the hand-off with the unit of work's `after_commit`
   ([transactions](../core/persistence/transactions.md)). A rollback drops it. Outside a unit of
   work each `save` commits on its own, so the events go out as it returns. By default every
   `DeliverableEventMixin` event goes out; `entities=` and `when=` narrow the selection, and a
   subclass overrides `publishes` and `publisher_of`.
4. **The row records how the delivery went.** A `DeliverableEventMixin` event is stamped in a unit
   of work of its own: `delivered_at` and `delivery["attempts"]` when it went out,
   `delivery["last_error"]` when it did not. A publisher that raises never undoes the commit.
   Neither field travels: `as_json()` leaves them out.
5. **A sweep hands on what never got its stamp.** `PublishOnCommit.redeliver` reads the rows with
   no `delivered_at` and hands them on again, from a [cron](../entrypoints/cron.md) or a
   [worker `Poll`](../entrypoints/workers.md).
6. **Consumers deduplicate by the event's id.** The id is a UUID v7 and stays the same across
   hand-offs. `Subscriber(receipts=...)` skips a bus that already handled that id in process; the
   [queue inbox](../entrypoints/queue.md#inbox) does the same for a broker delivery.

### Why publish on commit instead of a relay table

The polling relay is the textbook outbox. Sincpro keeps its durability and removes it as the
mandatory path, for three reasons:

- **Nothing extra to deploy for the common case.** A service that publishes on commit needs no
  relay process, no lease and no poll interval. The hand-off happens in the process that
  committed, right after the commit. The framework supports a sweep; it does not impose one.
- **Delivery state lives on the row, not in a checkpoint.** A checkpoint fits a log read by many
  independent readers. A bounded context hands its events to one place, the broker, and the broker
  already does fan-out, replay and per-consumer retention. Per-row state (`delivered_at`,
  `delivery`) needs no subscription tables and answers the audit question "when did this fact
  leave?" with a column.
- **The sweep is a recovery tool.** `redeliver` covers the window the fast path cannot: the
  process stopping between the commit and the hand-off, or a broker that refused the message. It
  runs where and when the project schedules it.

`Publisher(queue, forwarding=True)` adds store-and-forward in memory. The publish returns at once
with a `Future`. One thread per `Forwarding` sends the line in order, waits out a broker that is
down behind a [circuit breaker](reliability/circuit-breaker.md), and sets aside a message that
fails the same way every time. The line lives in the process; the stored row and `redeliver`
cover what a stopped process leaves in it.

<a id="redeliver"></a>

### Redelivery: claimed, paged, parked

`redeliver(repository, event_class, older_than=timedelta(minutes=1), limit=100, max_attempts=None)`
returns how many events it handed on.

- **Claimed with `FOR UPDATE SKIP LOCKED`.** On PostgreSQL, MySQL, MariaDB and Oracle each page is
  read with row locks that skip rows another transaction holds
  ([PostgreSQL locking clause](https://www.postgresql.org/docs/current/sql-select.html)). Several
  replicas running the sweep at the same moment never hand on the same event. `MemoryRepository`
  emulates the same claim. SQLite has no row locks.
- **Paged with a cursor.** The walk reads `limit` rows per page, oldest first by id, and continues
  with a cursor until `limit` events were handed on or the rows run out. A long run of skipped
  rows does not end the walk early.
- **`handed_at` per hand-off.** Before handing an event on, the sweep writes
  `delivery["handed_at"]`. A row handed less than `older_than` ago is passed over: its forwarded
  delivery is still on its way, or it just failed and waits its turn. Rows younger than
  `older_than` are left to the commit path that is still handing them on.
- **Parked at `max_attempts`.** A row tried `max_attempts` times or more is passed over, counted
  and reported in one warning, so a poison event stops consuming the `limit` of every run. It
  stays in the table until `max_attempts` is lifted or the row is stamped.

Each call runs in one unit of work. The claims, the `handed_at` notes and the stamps of a
synchronous publisher commit together at the end of the call. A stamp write that fails rolls back
the earlier stamps of that call; the next run hands those events on again and the consumer
discards the copies by event id. The row locks are held for the whole call, so size `limit` to
what the publisher hands on in a few seconds.

### The flow, end to end

```mermaid
sequenceDiagram
    autonumber
    participant F as Billing Feature
    participant R as Repository (unit of work)
    participant T as Event table
    participant P as PublishOnCommit
    participant Q as Publisher and queue
    participant C as Consumer (inbox or receipts)
    participant S as Cron or Poll

    F->>R: save(invoice) with InvoicePaid recorded
    R->>T: invoice row and event row, one transaction
    R-->>P: after_commit
    P->>Q: publish(InvoicePaid)
    Q->>C: deliver event e-1
    P->>T: stamp delivered_at and attempts
    Note over P,T: a crash before this stamp leaves the row unstamped
    S->>P: redeliver(repository, BillingEvent)
    P->>T: claim unstamped rows (FOR UPDATE SKIP LOCKED), write handed_at
    P->>Q: publish(InvoicePaid) again, same id e-1
    Q->>C: deliver e-1 again
    C-->>C: e-1 already handled: skipped
    P->>T: stamp delivered_at
```

<a id="select-delivery"></a>

## Select the delivery mechanism

| Mechanism | What it guarantees |
|---|---|
| Execution [start, completion or failure](../core/signals.md) | Observation of one call, in process. No delivery. |
| `SyncQueue` | The listening buses run in the publishing call. A listener's error reaches the publisher. |
| `BackgroundQueue` | Another OS process handles the event, for the tenant and the user who published it. The queue is in memory: at most once across a restart. |
| `Publisher(queue, forwarding=True)` | In order, retried with backoff while the broker is down. Lost if the process stops with messages in line. |
| Event table, `publish_on_commit` and `redeliver` | At least once from the commit to the broker. The row is the durable record. |
| Broker and [`QueueGateway`](../entrypoints/queue.md) | At least once from the broker to the handler, deduplicated by the inbox, settled by verdict. |
| [Change notice](../entrypoints/changes.md) | A client learns which view to reread. It carries no business record. |

Publish the event types other services depend on under an explicit, versioned `name`
(`billing.invoice.v1.paid`). `DeliverableEventMixin` warns at class definition when that name is
missing or unversioned, and the publisher warns once for any other event still published under
its class name: a rename would stop its consumers without an error.

## Executable example

The blocks run top to bottom as one module, with an in-memory repository and a `SyncQueue`
behind a switch that plays the broker going down.

### The fact and the context that hears it

```python
from dataclasses import dataclass

from sincpro_framework import Feature, BoundedContext
from sincpro_framework.ddd import DeliverableEventMixin, DomainEvent, Entity


@dataclass(kw_only=True)
class BillingEvent(DomainEvent):
    name = "billing.v1.event"                          # the context's base event class


@dataclass(kw_only=True)
class InvoicePaid(DeliverableEventMixin, BillingEvent):
    name = "billing.invoice.v1.paid"                   # the published contract
    amount: int = 0


@dataclass
class Invoice(Entity):
    number: str = ""
    balance: int = 0

    def pay(self, amount: int) -> None:
        self.balance -= amount
        self.record(InvoicePaid(amount=amount))        # recorded, never published here


accounting = BoundedContext("accounting", log_after_execution=False)
ledger: list[tuple[str, int]] = []


@accounting.feature(InvoicePaid)
class BookPayment(Feature):
    def execute(self, dto: InvoicePaid) -> None:
        if dto.amount <= 0:
            raise ValueError("accounting books no empty payment")
        ledger.append((dto.entity_id, dto.amount))
```

### The wiring: a repository that publishes on commit

```python
from typing import Any

from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.ddd.repositories import PublishOnCommit
from sincpro_framework.event_driven import Publisher, Subscriber
from sincpro_framework.event_driven.adapters.sync_queue import SyncQueue


class Broker:
    """A SyncQueue behind a switch: the broker an operator can take down."""

    def __init__(self, queue: SyncQueue) -> None:
        self.queue = queue
        self.down = False

    def put(self, message: Any) -> list[Any] | None:
        if self.down:
            raise ConnectionError("the broker refused the connection")
        return self.queue.put(message)

    async def aput(self, message: Any) -> list[Any] | None:
        return self.put(message)


receipts = InMemoryKeyValue()                            # which bus handled which event id
broker = Broker(SyncQueue(Subscriber(accounting, receipts=receipts)))
publishing = PublishOnCommit(Publisher(broker))
repository = MemoryRepository(publish_on_commit=publishing)
```

### After the commit, never before

```python
invoice = Invoice(number="F-1", balance=300)

with repository.context() as unit:
    invoice.pay(120)
    unit.save(invoice)
    assert ledger == []                                  # still undoable: nothing left yet
assert ledger == [(invoice.id, 120)]

[stored] = repository.fetch_all(InvoicePaid).items       # the event row, stamped
assert stored.delivered_at is not None and stored.delivery_attempts == 1
assert "delivered_at" not in stored.as_json()            # the stamp never travels

try:
    with repository.context() as unit:
        invoice.pay(50)
        unit.save(invoice)
        raise RuntimeError("the card was declined")
except RuntimeError:
    pass
assert ledger == [(invoice.id, 120)]                     # a rollback announces nothing
assert len(repository.fetch_all(InvoicePaid).items) == 1
```

### The broker is down: the row says so, the sweep recovers it

```python
from datetime import timedelta

broker.down = True
second = Invoice(number="F-2", balance=80)
second.pay(80)
repository.save(second)                                  # the commit stands

[waiting] = [one for one in repository.fetch_all(InvoicePaid).items if one.entity_id == second.id]
assert waiting.delivered_at is None
assert "refused the connection" in waiting.delivery["last_error"]

broker.down = False
assert publishing.redeliver(repository, InvoicePaid, older_than=timedelta(0)) == 1
assert ledger[-1] == (second.id, 80)
assert repository.get(InvoicePaid, waiting.id).delivery_attempts == 2
```

### The stamp was lost: the copy is discarded by event id

The process handed the event to the broker and stopped before the stamp. The row looks
undelivered, so the sweep hands it on again with the same id, and the receipts skip it.

```python
from sincpro_framework.ddd.entity import utc_now

handed = InvoicePaid(
    amount=40, entity_type="Invoice", entity_id="F-3", created_at=utc_now() - timedelta(minutes=5)
)
Publisher(broker).publish(handed)                        # accepted downstream
repository.add(handed)                                   # the row, never stamped

assert publishing.redeliver(repository, InvoicePaid) == 1
assert ledger.count(("F-3", 40)) == 1                    # booked once
assert repository.get(InvoicePaid, handed.id).delivered_at is not None
```

### A poison event is parked and stops blocking the rest

```python
empty = Invoice(number="F-4", balance=0)
empty.pay(0)                                             # accounting refuses it every time
repository.save(empty)

stranded = InvoicePaid(
    amount=10, entity_type="Invoice", entity_id="F-5", created_at=utc_now() - timedelta(minutes=5)
)
repository.add(stranded)                                 # the process stopped before the hand-off

assert publishing.redeliver(repository, InvoicePaid, older_than=timedelta(0), limit=1) == 1
assert ("F-5", 10) not in ledger                         # the poison took the one hand-off

parked_after_two = publishing.redeliver(
    repository, InvoicePaid, older_than=timedelta(0), limit=1, max_attempts=2
)
assert parked_after_two == 1
assert ledger[-1] == ("F-5", 10)                         # poison parked, the rest goes on
```

## Reference

### Recording and storing

| Name | Where | What it does |
|---|---|---|
| `DomainEvent` | `sincpro_framework.ddd` | An `Entity` with the envelope: `id` (UUID v7), `name` (wire name, a class attribute), `created_at`, `entity_type`, `entity_id`, `entity_display`, `entity_version`, `actor`, `correlation_id`, `causation_id`, `label` |
| `Entity.record(event)`, `pull_events()` | `sincpro_framework.ddd` | Records on the aggregate with its type, identity and the execution chain; pulling hands the events back and forgets them |
| `DeliverableEventMixin` | `sincpro_framework.ddd` | Marks a contract other contexts hear; adds `delivered_at`, `delivery`, `delivery_attempts`, `delivered(at, attempts)`, `failed(error, attempts)`; warns on a missing or unversioned `name` |
| `template_table.event_table(name, metadata)`, `map_events(registry, base, table)` | `sincpro_framework.data_layer.orm` | One event table per bounded context; every subclass of `base` is stored there, its `name` the discriminator |

### Publishing on commit

| Name | Signature | Behaviour |
|---|---|---|
| `publish_on_commit=` | `Repository(database, hooks, publish_on_commit=...)`, `MemoryRepository(publish_on_commit=...)` | Takes a publisher, or a `PublishOnCommit` |
| `PublishOnCommit` | `(publisher, entities=(), when=None)` | In `sincpro_framework.ddd.repositories` |
| `publishes(event)` | override | `True` for a `DeliverableEventMixin` event recorded by one of `entities`, or by a class that [extends](../core/persistence/extensions.md) it, and admitted by `when` |
| `publisher_of(event)` | override | The publisher for that event; the given one by default |
| `redeliver(repository, event_class, older_than, limit, max_attempts)` | defaults `timedelta(minutes=1)`, `100`, `None` | Hands on unstamped rows older than `older_than`, oldest first; returns the number handed on |

| `delivery` key | Written by | Meaning |
|---|---|---|
| `attempts` | the stamp | Hand-offs tried, delivered or not |
| `last_error` | the stamp | Why the last hand-off failed |
| `handed_at` | `redeliver` | When the sweep last handed the row on (ISO 8601, UTC) |

Guarantees: events go out after the commit, in the order they were recorded; a rollback drops
them; an aggregate saved twice hands each event on once; a publisher that raises never undoes the
commit; an event saved as a record of its own goes out when it was never tried.

### Carrying

| Name | Where | Behaviour |
|---|---|---|
| `Publisher(queue, forwarding=False)` | `sincpro_framework.event_driven` | `publish(event)` returns `None`; `publish(event, ResponseDTO)` returns the one answer of a `SyncQueue` with one listening bus and is refused otherwise |
| `Publisher(queue, forwarding=True)` or `forwarding=Forwarding(...)` | `sincpro_framework.event_driven` | `publish(event)` returns `Future[Forwarded]` at once |
| `Forwarding(name, breaker, hooks, wait, longest_wait)` | `sincpro_framework.event_driven` | One thread, in order, backoff from `wait` doubling up to `longest_wait`; a `PERMANENT` failure is set aside |
| `Forwarded` | `sincpro_framework.event_driven` | `attempts`, `delivered_at`, `last_error`, `set_aside` |
| `ForwardingHook` | `sincpro_framework.event_driven` | `after_delivery(message, forwarded)`, `after_failure(message, forwarded)` |
| `SyncQueue(subscriber)` or `SyncQueue(build_subscriber)` | `sincpro_framework.event_driven.adapters.sync_queue` | Runs the subscriber in the call |
| `BackgroundQueue(build_subscriber)` | `sincpro_framework.event_driven.adapters.background_queue` | `start()` spawns a worker process; `stop()` ends it, and so does the end of its service, killed or not; in memory |
| `Subscriber(*buses, receipts=None, keep_for=timedelta(days=1))` | `sincpro_framework.event_driven` | Runs every bus that registered the event's name; with `receipts`, a redelivery runs only the buses that have not handled that event id. `handle(event, carried)` opens each one with the context a message brought |

A `DomainEvent` published inside an execution goes out as a copy caused by it and in its flow
(`causation_id`, `correlation_id`), as described in [execution context](../core/context.md).
`QueueContract` (`sincpro_framework.test_environment.unit`) proves that a queue carries the event, the
flow and the execution chain the same way as `SyncQueue`; see the
[queue entrypoint](../entrypoints/queue.md#parity).

## What it does not do, and known limits

- **No exactly-once hand-off to the broker.** The window between the broker accepting an event
  and the stamp committing produces a copy on the next sweep. Consumers deduplicate by event id.
- **No durable record without an event table.** On the SQL `Repository`, an event class with no
  mapped table is published on commit and never stored: a crash between the commit and the
  hand-off loses it, and `redeliver` has nothing to find.
- **No sweep by default.** `redeliver` runs only where the project schedules it: a
  [cron](../entrypoints/cron.md) or a [worker `Poll`](../entrypoints/workers.md).
- **One transaction per sweep.** Row locks are held for the whole call; a failed stamp write
  rolls back the stamps of that call and those events are sent again.
- **No per-entity order across a failure.** The commit path keeps record order and the sweep
  walks oldest first, but a failed or parked event does not hold back the later events of the
  same invoice. Order on a broker is per key ([brokers](brokers.md)).
- **The forwarding line is memory.** Messages still in line when the process stops are not sent;
  the stamp and the sweep recover the stored ones.
- **Parked events wait for a person.** No bus operation lists or resubmits them;
  [issue #211](https://github.com/Sincpro-SRL/sincpro_framework/issues/211) tracks it. Query the
  event table for rows with no `delivered_at` and `delivery["attempts"]` at the threshold.
- **The stamp is not part of the business transaction.** It commits in a unit of work of its own
  after the commit, so a reader briefly sees the event row without its stamp.

[Publication and redelivery](../../sincpro_framework/ddd/repositories/publication.py) ·
[DeliverableEventMixin](../../sincpro_framework/ddd/events/mixins/deliverable.py) ·
[Publisher](../../sincpro_framework/event_driven/entrypoint/publisher.py) ·
[Forwarding](../../sincpro_framework/event_driven/entrypoint/forwarding.py) ·
[Publish-on-commit and redelivery tests](../../tests/ddd/repositories/test_publish_on_commit.py) ·
[Queue contract tests](../../tests/event_driven/test_queue_contract.py) ·
[Brokers](brokers.md) · [Queue entrypoint](../entrypoints/queue.md) · [Workers](../entrypoints/workers.md)
