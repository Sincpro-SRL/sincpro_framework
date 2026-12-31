# Queue entrypoint

`QueueGateway` is the door a broker opens into a service: the domain events its bounded contexts
hear and the Commands they accept from other services. It runs every delivery through one path
(producer check, decode, inbox, bus, verdict) and settles it with the broker from what happened.
How a fact leaves a service is [domain events and reliable delivery](../application_components/events.md);
this page is how it arrives.

## The problem: the invoice issued twice, and the one never issued

Sales publishes "issue the invoice for order O-17" to billing through a broker. Billing must issue
exactly one invoice.

- **The handler fails and the message is gone.** FastStream's per-broker defaults acknowledge on
  arrival on Kafka (`ACK_FIRST`) and reject on error elsewhere. A database timeout then drops the
  order: at most once.
- **The broker redelivers after a success.** Billing wrote the invoice and its replica restarted
  before the acknowledgement. The broker delivers the message again and billing issues a second
  invoice.
- **One malformed message blocks the rest.** A body that never decodes is redelivered forever and
  holds its Kafka partition.
- **Anyone on the broker can make billing work.** A Command consumed without a declaration is a
  public API nobody designed.

## The engineering concept

The consumer side of messaging has well-known names in Hohpe and Woolf's *Enterprise Integration
Patterns*:

| Pattern | What it means here |
|---|---|
| [Event-Driven Consumer](https://www.enterpriseintegrationpatterns.com/patterns/messaging/EventDrivenConsumer.html) | The broker pushes each delivery to a subscription; the gateway runs the bus |
| [Competing Consumers](https://www.enterpriseintegrationpatterns.com/patterns/messaging/CompetingConsumers.html) | The replicas of one service share a consumer group; each delivery reaches one of them |
| [Guaranteed Delivery](https://www.enterpriseintegrationpatterns.com/patterns/messaging/GuaranteedMessaging.html) | A delivery is acknowledged only after the handler ran, so a crash leads to a redelivery, never a loss |
| [Dead Letter Channel](https://www.enterpriseintegrationpatterns.com/patterns/messaging/DeadLetterChannel.html) | A delivery that can never succeed leaves the channel with its reason, so it stops blocking the rest |
| [Idempotent Receiver](https://www.enterpriseintegrationpatterns.com/patterns/messaging/IdempotentReceiver.html) ([Idempotent Consumer](https://microservices.io/patterns/communication-style/idempotent-consumer.html)) | A redelivery of a processed message is recognised and not run again |

Acknowledging after the handler gives **at-least-once** delivery; the inbox turns the copies into
one run. Messages carry their identity in a [CloudEvents 1.0](https://github.com/cloudevents/spec/blob/v1.0.2/cloudevents/spec.md)
envelope, and the gateway documents its channels as an [AsyncAPI 3.0](https://www.asyncapi.com/docs/reference/specification/v3.0.0)
document.

## How the industry solves it, and the alternatives

| Approach | How it works | Trade-off |
|---|---|---|
| Kafka consumer committing offsets after processing ([delivery semantics](https://kafka.apache.org/documentation/#semantics)) | The offset moves only once the record was handled | At least once; a failing record blocks its partition unless it is copied elsewhere; deduplication is the application's |
| RabbitMQ manual acknowledgements ([consumer acknowledgements](https://www.rabbitmq.com/docs/confirms)) | `basic.ack` after handling, `basic.nack` to redeliver, a dead-letter exchange for rejects | At least once; only quorum queues count deliveries, so a classic queue redelivers a poison message without limit |
| Amazon SQS ([visibility timeout](https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-visibility-timeout.html)) | A received message is hidden for the timeout and deleted on success; a redrive policy moves it to a dead-letter queue | At least once; a handler slower than the timeout runs twice |
| Celery with `acks_late` ([tasks](https://docs.celeryq.dev/en/stable/userguide/tasks.html)) | The task message is acknowledged after the task returns | At least once for tasks; idempotency and dead letters are left to the project |
| FastStream alone | One decorator per subscriber; acknowledgement by policy | Each broker's default differs, and inbox, producer policy and dead-letter reasons are written by hand |

## How Sincpro does it, where it differs, and why

### What is consumed, and from whom

- **An event a context registered is heard.** Registering a Feature for a `DomainEvent` is the
  declaration; `@queue.hears(group=..., channel=...)` only moves it to another consumer group or
  channel. Each context hears in its own consumer group (its alias, or the gateway group's
  `namespace`), so billing and audit each get their copy.
- **A Command is consumed only where it is declared.** `@queue.consumes(channel, producers=...,
  max_attempts=..., concurrency=...)` binds one Command to one channel, point to point. Without
  the declaration no broker can make the service run it.
- **`producers=` is checked before decoding.** A delivery whose producer is not listed, or names
  none, is dead-lettered as `PRODUCER_NOT_ALLOWED` and logged as a security event. The producer is
  `ce_source` by default; `QueueOptions(identify=rabbit_user_id)` uses the RabbitMQ `user-id` the
  broker validates. Who may run the use case is decided by the bus's `AccessControl`, with the
  headers as `Credentials(transport="queue")`.
- **The build refuses an ambiguous surface**, every reason at once: two handlers on one command
  channel, a command channel that also carries events, `max_attempts` or `concurrency` below 1,
  and a `time_limit` not below the inbox's `in_progress_for`.

<a id="settlement"></a>

### Settlement: a verdict per delivery

Every subscription settles manually. The gateway never uses FastStream's per-broker default,
because on Kafka that default is at most once. The verdict comes from the failure classification
every wire shares ([failures](../core/failures.md)):

| What happened | Verdict | Settled as |
|---|---|---|
| The bus handled it | `ACK` | ack |
| A redelivery of a message the inbox saw complete | `REPLAY` | ack; the bus does not run |
| An event nobody here handles, on a shared channel | `SKIP` | ack |
| Conflict, in progress, exhausted, unavailable, internal error, time limit | `RETRY` | nack, or a counted copy; dead letter at `max_attempts` |
| Undecodable, invalid DTO, unauthenticated, permission denied, producer not allowed, not found, key reused, domain error, expired | `DEAD_LETTER` | the dead-letter channel, or the broker's own |

The dead-letter reason is a stable UPPER_SNAKE string: the error's class when the producer may
read it (`DOMAIN_ERROR`), the failure kind otherwise (`INTERNAL`), or the gateway's own
(`PRODUCER_NOT_ALLOWED`, `UNDECODABLE`, `EXPIRED`, `KEY_REUSED`, `IN_PROGRESS`, `TIME_LIMIT`).
When several contexts hear one delivery, the worst verdict settles it, in the order `RETRY`,
`DEAD_LETTER`, `ACK`, `REPLAY`, `SKIP`; the inbox keeps the contexts that completed from running
again on the retry.

| Broker | Consumer group | Attempts counted by | Retry by default | Dead letter by default |
|---|---|---|---|---|
| Kafka | `group_id` | `sincpro-attempts` header | `RetryBy.REPUBLISH`: a counted copy, then ack (a nack would block the partition) | `DeadLetterBy.CHANNEL`: a copy to `{channel}.dlq`, then ack |
| RabbitMQ | the queue | `x-delivery-count` (quorum queues) | `RetryBy.NACK` | `DeadLetterBy.NATIVE`: reject to the dead-letter exchange |
| Redis Pub/Sub | none | `sincpro-attempts` header | `RetryBy.REPUBLISH` | `DeadLetterBy.CHANNEL` |
| NATS | queue group | JetStream `num_delivered` | `RetryBy.NACK`, held for the wait | `DeadLetterBy.CHANNEL` |
| Amazon SQS (`SqsBroker`) | the queue | the receive count | `RetryBy.NACK`, held for the wait | `DeadLetterBy.NATIVE`: visible again, moved by the redrive policy once its receives run out |

The attempt count is the larger of the broker's count and the `sincpro-attempts` header. A copy
on the dead-letter channel keeps the body and the CloudEvents headers and adds
`sincpro-dead-letter-reason`, `sincpro-dead-letter-kind`, `sincpro-dead-letter-from` and
`sincpro-attempts`. When a copy cannot be published, the delivery is nacked: nothing is
acknowledged that was not written somewhere.

A retry waits what its failure declared (a `RateLimited` turn, a `CircuitOpen` remainder, any
`retry_after`) plus its own backoff: one second, multiplied by `retry_backoff` per attempt, at
random up to that value (`retry_jitter`), never longer than `max_retry_wait`. SQS and NATS
JetStream hold the message for the wait. Kafka, RabbitMQ and Redis carry it back at once unless
`consumer_waits=True`, in which case the consumer holds the delivery (and, on Kafka, its
partition) for the wait.

<a id="inbox"></a>

### The inbox: at least once, run once

Before the bus runs, each context claims the delivery in an `IdempotencyRecords` store under
`inbox:{context.Command}:{source}:{id}`. The key is per context, so a retry re-runs only the
context that failed.

| The claim finds | Result |
|---|---|
| Nothing | This delivery runs (`WON`) |
| The same body, completed | `REPLAY`: acknowledged without running |
| The same body, still running elsewhere | `RETRY` as `IN_PROGRESS` |
| Another body under the same source and id | `DEAD_LETTER` as `KEY_REUSED` |

A failure releases the claim so the retry runs at once. The completed mark is remembered for
`keep_for` (a day). The default store is in this process's memory, which covers one replica;
`KeyValueRecords(RedisKeyValue(...))` shares it across replicas, and
`DatabaseIdempotencyRecords(database, table)` keeps it in SQL.

**When the mark commits** is a choice, `QueueOptions.inbox_completion`:

| `InboxCompletion` | The mark | Guarantee |
|---|---|---|
| `AFTER_THE_RUN` (default) | A commit of its own once the run ended | The run opens its units of work as it pleases: any isolation, any database. A replica that dies between the business commit and the mark runs the message again once the claim expires. |
| `WITH_THE_RUN` | Inside the records' unit of work; the run's repositories join it | With `DatabaseIdempotencyRecords` on the use case's own database, the business writes and the mark are one commit: exactly once within that database. A use case that asks its unit of work for other options, such as an isolation level, is refused because it joins. |

`WITH_THE_RUN` is the inbox counterpart of the [Transactional
Outbox](https://microservices.io/patterns/data/transactional-outbox.html): the receipt is written
with the effect. `KeyValueRecords` have no transaction to share: over them the mark commits on
its own, as under `AFTER_THE_RUN`.

**A run past `time_limit` is abandoned.** The gateway stops waiting, retries the delivery as
`TIME_LIMIT`, and sets `self.context.cancelled` for the run, which keeps going on its thread. An
abandoned run never marks the delivery, and its claim stays held until `in_progress_for`
expires, so a redelivery never runs beside it. Under `WITH_THE_RUN` the abandoned run's writes
roll back with its unit of work and the retry makes them once. Under `AFTER_THE_RUN` its writes
commit and the retry, after the claim expires, runs again. A run abandoned while its mark is
being written commits the mark and the writes together, and the retry is replayed.

The inbox keys the **delivery** on the wire. [`@idempotency.once`](../application_components/reliability/idempotency.md)
keys the **business request** on the bus. Both stand on the same port, at two stages.

<a id="identify-and-complete-a-delivery"></a>

### Identify a delivery

The envelope is CloudEvents 1.0 in **binary mode**: the attributes ride in headers and the body
stays the payload. `Envelope.headers_for(message, source=..., id=...)` writes `ce_id`,
`ce_source`, `ce_type`, `ce_subject`, `ce_time`, `ce_correlationid`, `ce_causationid` and
`ce_specversion`, plus `traceparent`, `tracestate` and the execution's context. `FastStreamQueue`
and the Amazon queues call it for every message they publish; a producer that writes its own
messages calls it directly. The gateway reads the `ce_` (Kafka), `ce-` (HTTP) and
`cloudEvents:` / `cloudEvents_` (AMQP) spellings.

The inbox id is the CloudEvents `id`, else a `DomainEvent`'s own `id`, else the broker's message
id. `FastStreamQueue` and the Amazon queues stamp the envelope with the event's id, so an event
that `PublishOnCommit.redeliver` hands on again arrives with the same id and is replayed, not run.
A producer retrying a Command publishes the same headers again for the same reason.

The context the message carries (`sincpro-context`, `baggage`) is a caller's word by default: auth
drops the user and tenant of a message nobody signed. `QueueOptions(trust_context=True)` declares
a queue only this system's services write to, and then that context is the producer's word. A
consumer that shares its context store with the producer (`store_context_in`) works in the producer's
own context, read live, on either ([what crosses](../core/context.md#propagation)). The
bus runs inside the producer's trace, as its child, and its execution is caused by the message
(`causation_id`) in the producer's flow (`correlation_id`).

### The path of one delivery

```mermaid
flowchart TD
    D[Delivery from the broker] --> E{Producer allowed?}
    E -- no --> DL[DEAD_LETTER: PRODUCER_NOT_ALLOWED]
    E -- yes --> X{Expired?}
    X -- yes --> DL2[DEAD_LETTER: EXPIRED]
    X -- no --> DC{Decodes as the DTO?}
    DC -- no --> DL3[DEAD_LETTER: UNDECODABLE]
    DC -- yes --> C{Inbox claim}
    C -- completed --> RP[REPLAY: ack, bus not run]
    C -- running elsewhere --> RT[RETRY: IN_PROGRESS]
    C -- another body --> DL4[DEAD_LETTER: KEY_REUSED]
    C -- won --> B[Bus runs: identity, context, trace]
    B -- returns --> M[Mark completed: after the run, or with it]
    M --> A[ACK]
    B -- raises --> R[Release the claim]
    R --> K{Failure kind}
    K -- transient --> RT2[RETRY: nack or counted copy]
    K -- permanent --> DL5[DEAD_LETTER with reason]
    RT2 -- attempts reach max_attempts --> DL5
    B -- past time_limit --> TL[RETRY: TIME_LIMIT, claim kept, no mark]
```

## Executable example

The blocks run top to bottom as one module on FastStream's in-memory Kafka test broker (the
`faststream` extra), with billing's invoices and inbox in one SQLite file so the inbox mark
commits with the invoice.

### Billing consumes one Command, from sales only

```python
import asyncio
from dataclasses import dataclass
from typing import Any

from faststream import Context, StreamMessage
from faststream.kafka import KafkaBroker, TestKafkaBroker
from sqlalchemy import Column, Integer, Text
from sqlalchemy.orm import registry

from sincpro_framework import DataTransferObject, Feature, BoundedContext
from sincpro_framework.data_layer.orm import (
    Database,
    DatabaseIdempotencyRecords,
    Repository,
    map_aggregates,
    template_table,
)
from sincpro_framework.ddd import Entity
from sincpro_framework.ddd.exceptions import DomainError
from sincpro_framework.entrypoints import queue


@dataclass
class Invoice(Entity):
    order_id: str = ""
    amount: int = 0


billing_tables = registry()
invoice_table = template_table.entity_table(
    "invoice",
    billing_tables.metadata,
    Column("order_id", Text, nullable=False, unique=True),
    Column("amount", Integer, nullable=False),
)
inbox_table = template_table.idempotency_table("inbox_record", billing_tables.metadata)
map_aggregates(billing_tables, {Invoice: invoice_table})

database = Database("sqlite:///billing.sqlite3")
billing_tables.metadata.create_all(database.engine)
repository = Repository(database)


class CommandIssueInvoice(DataTransferObject):
    order_id: str
    amount: int


billing = BoundedContext("billing", log_after_execution=False)
billing.add_dependency("repository", repository)
tax_service = {"failures_left": 1}


@billing.feature(CommandIssueInvoice)
@queue.consumes("billing.invoices.issue", producers=("urn:svc:sales",), max_attempts=3)
class IssueInvoice(Feature):
    repository: Repository

    def execute(self, dto: CommandIssueInvoice) -> None:
        if dto.amount <= 0:
            raise DomainError("an invoice is never zero or negative")
        if dto.order_id == "O-18" and tax_service["failures_left"]:
            tax_service["failures_left"] -= 1
            raise ConnectionError("the tax service did not answer")
        self.repository.save(Invoice(order_id=dto.order_id, amount=dto.amount))
```

### The gateway, with the inbox committed with the run

```python
from sincpro_framework.entrypoints import QueueGateway
from sincpro_framework.entrypoints.adapters.queue import (
    DEAD_LETTER_REASON,
    InboxCompletion,
    QueueOptions,
)
from sincpro_framework.event_driven import ATTEMPTS_HEADER, Envelope

broker = KafkaBroker("kafka:9092")
gateway = QueueGateway(
    broker,
    [billing],
    options=QueueOptions(
        inbox=DatabaseIdempotencyRecords(database, inbox_table),
        inbox_completion=InboxCompletion.WITH_THE_RUN,
    ),
)
subscriptions = gateway.build()
assert [one.channel for one in subscriptions] == ["billing.invoices.issue"]

dead_letters: list[dict[str, Any]] = []


@broker.subscriber("billing.invoices.issue.dlq")
async def parked(message: StreamMessage[Any] = Context("message")) -> None:
    dead_letters.append(dict(message.headers))


def from_sales(order_id: str, amount: int, message_id: str) -> tuple[bytes, dict[str, str]]:
    """What sales publishes: the Command as JSON, its CloudEvents envelope in the headers."""
    command = CommandIssueInvoice(order_id=order_id, amount=amount)
    headers = Envelope.headers_for(command, source="urn:svc:sales", id=message_id)
    return command.model_dump_json().encode(), headers


async def delivered(*messages: tuple[bytes, dict[str, str]]) -> None:
    async with TestKafkaBroker(broker) as connected:
        for body, headers in messages:
            await connected.publish(body, "billing.invoices.issue", headers=headers)
```

### A redelivery is replayed, a transient failure retried, a refusal dead-lettered

```python
order = from_sales("O-17", 120, "m-17")
asyncio.run(delivered(order, order))                     # the broker delivers it twice
assert repository.pluck(Invoice, "order_id") == ["O-17"]  # one invoice

asyncio.run(delivered(from_sales("O-18", 80, "m-18")))   # fails once, retried by a counted copy
assert sorted(repository.pluck(Invoice, "order_id")) == ["O-17", "O-18"]

asyncio.run(delivered(from_sales("O-19", 0, "m-19")))    # a domain refusal never succeeds
[refused] = dead_letters
assert refused[DEAD_LETTER_REASON] == "DOMAIN_ERROR"
assert refused[ATTEMPTS_HEADER] == "1"                   # dead-lettered at once, not retried
```

### An event handed on twice runs once, by its own id

The producer's `PublishOnCommit.redeliver` hands an event on again with the same id. The queue
stamps that id in the envelope, and the inbox replays the copy.

```python
from sincpro_framework.ddd import DomainEvent
from sincpro_framework.event_driven.adapters.faststream import FastStreamQueue


@dataclass(kw_only=True)
class OrderPaid(DomainEvent):
    name = "sales.order.v1.paid"
    amount: int = 0


heard: list[str] = []


@billing.feature(OrderPaid)
class NoteOrderPaid(Feature):
    def execute(self, dto: OrderPaid) -> None:
        heard.append(dto.entity_id)


events = KafkaBroker("kafka:9092")
QueueGateway(events, [billing]).build()


async def handed_twice() -> None:
    paid = OrderPaid(entity_type="Order", entity_id="O-17", amount=120)
    async with TestKafkaBroker(events):
        sales = FastStreamQueue(events, source="urn:svc:sales")
        await sales.aput(paid)
        await sales.aput(paid)                           # the redelivery sweep, same id


asyncio.run(handed_twice())
assert heard == ["O-17"]
```

<a id="parity"></a>

### SyncQueue and a broker behave the same

`QueueContract` is a test class to inherit: answer `delivered` with a queue whose messages reach
the subscriber, and its tests prove the event, the tenant, the correlation and the causation
arrive as they were sent. Run it for `SyncQueue` in unit tests and for the broker the service
deploys on, and the in-process tests stand for production. Under pytest the methods run on their
own; here they are called directly.

```python
from collections.abc import Callable

from sincpro_framework.entrypoints import subscribe
from sincpro_framework.event_driven import Queue, Subscriber
from sincpro_framework.event_driven.adapters.sync_queue import SyncQueue
from sincpro_framework.test_environment.unit import QueueContract


class TestSyncQueue(QueueContract):
    def delivered(self, subscriber: Subscriber, publish: Callable[[Queue], None]) -> None:
        publish(SyncQueue(subscriber))


class TestKafkaQueue(QueueContract):
    def delivered(self, subscriber: Subscriber, publish: Callable[[Queue], None]) -> None:
        kafka = KafkaBroker("kafka:9092")
        subscribe(kafka, subscriber)

        async def scenario() -> None:
            async with TestKafkaBroker(kafka):
                carrier = FastStreamQueue(kafka).start()
                await asyncio.to_thread(publish, carrier)
                carrier.stop()

        asyncio.run(scenario())


for contract in (TestSyncQueue(), TestKafkaQueue()):
    contract.test_an_event_reaches_every_context_that_hears_its_name_as_it_was_sent()
    contract.test_the_flow_and_the_execution_chain_arrive_with_the_event()
```

## Reference

### Gateway and declarations

| Name | Behaviour |
|---|---|
| `QueueGateway(broker, buses, options=None, exposure=Exposure.DECLARED, port=None)` | `sincpro_framework.entrypoints`; a broker is a FastStream broker or any `Broker` (`SqsBroker`) |
| `gateway.build()` | Validates the surface and registers one subscription per channel and consumer group; returns the `Subscription`s |
| `gateway.group(billing, prefix=..., namespace=...)` | A channel prefix and a consumer group for that context |
| `gateway.bind(Command, QueueBinding(...))`, `gateway.override(Command, max_attempts=...)` | Shape a binding at the composition root |
| `gateway.manifest()`, `gateway.asyncapi()` | The surface for a CI snapshot; the AsyncAPI 3.0 document FastStream generates |
| `await gateway.consume(message, as_=Command, decode=None, channel=None)` | Full control: a hand-written subscriber (`ack_policy=AckPolicy.MANUAL`) runs the same path and gets the `Verdict` |
| `subscribe(broker, subscriber, channel_of_name=by_name, options=None)` | The events of a `Subscriber`'s buses only, through the same gateway ([brokers](../application_components/brokers.md)) |
| `@queue.consumes(channel, producers=(), max_attempts=None, concurrency=None)` | `sincpro_framework.entrypoints`; one Command, one channel |
| `@queue.hears(group=None, channel=None, max_attempts=None, concurrency=None)` | Moves a heard event to another group or channel |

### `QueueOptions`

| Option | Default | Meaning |
|---|---|---|
| `inbox` | in-memory `KeyValueRecords` | Where deliveries are claimed; `None` turns the inbox off |
| `inbox_completion` | `InboxCompletion.AFTER_THE_RUN` | When the mark commits; `WITH_THE_RUN` joins the run's unit of work |
| `max_attempts` | `5` | For bindings that declare none |
| `retry_by`, `dead_letter_by` | the broker's | `RetryBy.NACK`, `RetryBy.REPUBLISH`; `DeadLetterBy.CHANNEL`, `DeadLetterBy.NATIVE` |
| `dead_letter_suffix` | `".dlq"` | The dead-letter channel's suffix |
| `time_limit` | `None` | How long one run may take; below `in_progress_for` and the broker's visibility timeout |
| `in_progress_for` | 5 minutes | How long a claim holds a running delivery |
| `keep_for` | 1 day | How long a completed delivery is remembered |
| `expires_after` | `None` | A message whose `ce_time` is older is dead-lettered as `EXPIRED` |
| `retry_backoff`, `retry_jitter`, `max_retry_wait` | `2.0`, `True`, 1 minute | A retry's own wait |
| `consumer_waits` | `False` | On Kafka, RabbitMQ and Redis, the consumer holds the delivery for the wait |
| `identify` | `by_envelope_source` | Who produced a message; `rabbit_user_id` on RabbitMQ |
| `trust_context` | `False` | The carried context is the producer's word |
| `subscription_of` | `None` | Declares a subscription the defaults do not cover (quorum queue, exchange per group, Redis Stream) |

### Verdicts and headers

| Name | Values |
|---|---|
| `Settlement` | `ACK`, `REPLAY`, `SKIP`, `RETRY`, `DEAD_LETTER` |
| `Verdict` | `settlement`, `kind`, `reason`, `attempts`, `command`, `retry_after` |
| `InboxCompletion` | `AFTER_THE_RUN`, `WITH_THE_RUN` |
| `inbox_key(binding, source, message_id)` | `inbox:{binding}:{source}:{message_id}` |
| `DEAD_LETTER_REASON`, `DEAD_LETTER_KIND`, `DEAD_LETTER_FROM` | `sincpro-dead-letter-reason`, `-kind`, `-from` |
| `ATTEMPTS_HEADER`, `EVENT_HEADER` (`sincpro_framework.event_driven`) | `sincpro-attempts`, `sincpro-event` |
| `Envelope.headers_for(message, source, type, id, subject, context)`, `Envelope.of(headers)` | Write and read the CloudEvents envelope |
| `QueueContract` (`sincpro_framework.test_environment.unit`) | The parity tests every `Queue` owes a listener |

Names without a module are in `sincpro_framework.entrypoints.adapters.queue`.

## What it does not do, and known limits

- **No exactly-once across stores.** `WITH_THE_RUN` gives one commit only when the records live on
  the use case's own database. A call to an external API inside the handler needs its own
  idempotency key.
- **No delivery guarantee on Redis Pub/Sub or core NATS.** They have no acknowledgement:
  delivery there is at most once whatever the verdict. Use Redis Streams or NATS JetStream through
  `subscription_of`.
- **No delivery count on RabbitMQ classic queues.** With the default nack they redeliver without
  limit; use a quorum queue or `retry_by=RetryBy.REPUBLISH`.
- **RabbitMQ consumer groups share one queue.** Every group subscribes the queue named after the
  channel, so two services hearing one event compete for it. Declare a queue per group bound to
  an exchange with `subscription_of`.
- **No order across a retry.** A counted copy goes to the back of the channel. Order holds per
  key, with a concurrency of one per key.
- **The broker's visibility timeout is not checked.** Keep `time_limit` and `max_retry_wait`
  below it and below Kafka's `max.poll.interval.ms`.
- **A crashed replica's claim holds until `in_progress_for`.** Redeliveries in that window are
  retried as `IN_PROGRESS` and count as attempts; size `max_attempts` and the retry wait so the
  claim expires first.
- **No payload schema in AsyncAPI.** The document lists channels and `receive` operations; the
  subscriber reads the raw message, so FastStream has no annotation to derive a payload from.
- **No signed envelopes.** A producer's identity is `ce_source` or the broker-validated user.

[Gateway](../../sincpro_framework/entrypoints/entrypoint/queue.py) ·
[Wire and options](../../sincpro_framework/entrypoints/adapters/queue/wire.py) ·
[Inbox](../../sincpro_framework/entrypoints/adapters/queue/inbox.py) ·
[Verdicts](../../sincpro_framework/entrypoints/adapters/queue/verdicts.py) ·
[Broker flavours](../../sincpro_framework/entrypoints/adapters/queue/flavours.py) ·
[QueueContract](../../sincpro_framework/test_environment/unit/contracts/queue.py) ·
[Settlement and inbox tests](../../tests/entrypoints/adapters/queue/test_queue_settlement.py) ·
[Inbox with the run tests](../../tests/data_layer/orm/test_idempotency_records.py) ·
[Queue contract tests](../../tests/event_driven/test_queue_contract.py) ·
[Events and publication](../application_components/events.md) · [Workers](workers.md)
