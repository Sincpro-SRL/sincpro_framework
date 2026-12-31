# Publish over a broker

`FastStreamQueue` takes the messages of a service to Kafka, RabbitMQ, Redis or NATS, where another service hears them.
It is one of the queues that a [`Publisher`](events.md) accepts, so what publishes does not change when the broker
does. How a message arrives, is acknowledged and is not attended twice is the [queue entrypoint](../entrypoints/queue.md).

## The problem: accounting was down, and the payment was never booked

Billing charges an invoice and tells accounting with an HTTP call. On Friday accounting is being updated. The call
fails, billing logs it, and the payment is not booked. On Monday sales wants to know about payments too, and billing
has to be changed to call one more service.

With a broker between them billing says it once, and whoever wants to listens when it can. It brings its own work: a
connection that lives in a loop of asyncio, in a program that is not asynchronous. A message that says in each service
a different thing of who sent it and why. And two payments of the same invoice that arrive in the other order.

## The engineering concept

- **[Publish-Subscribe Channel](https://www.enterpriseintegrationpatterns.com/patterns/messaging/PublishSubscribeChannel.html)**:
  who publishes does not know who listens. Each one that listens receives its copy.
- **[Channel Adapter](https://www.enterpriseintegrationpatterns.com/patterns/messaging/ChannelAdapter.html)**: the
  application talks to a channel, and one piece knows the broker.
- **The order is by key.** A broker does not keep one order for everything. Kafka keeps it
  [within a partition](https://kafka.apache.org/documentation/#design), so what has to arrive in order shares a key.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| Calling the other service | HTTP, and retrying | The simplest between two. When one is down, both are |
| The client of the broker in each use case | `producer.send(...)` | All of its options. The broker is in every use case, and so are its connection and its headers |
| [Celery](https://docs.celeryq.dev/en/stable/getting-started/introduction.html) | Tasks: a function that is run elsewhere | Very used for work in the background. It says "do this", and not "this happened" |
| Reading the log of the database ([Debezium](https://debezium.io/documentation/reference/stable/index.html)) | Each change of a row is a message | Nothing is lost and no code publishes. What travels are rows, and not facts of the business |

## How Sincpro does it, and why

- **The broker is chosen where the service is composed.** `Publisher(FastStreamQueue(broker))`. A Feature publishes an
  event, and in a test the queue is [one of memory](events.md).
- **The driver is of [FastStream](https://faststream.ag2.ai/latest/).** Its four brokers have the same calls, so one
  class serves for all, and the options of each one, partitions, exchanges, security, are given to it as they are.
- **`start()` gives it a loop of its own.** In a thread, with the connection open there. A program that is not
  asynchronous publishes and waits until the broker has the message, so an error is seen where it was published.
- **Each message says who it is.** Its identity, its type, who sent it, what caused it, the trace and the context, in
  the headers and with the names of [CloudEvents](../entrypoints/queue.md#identify-and-complete-a-delivery). They are
  read in the thread that publishes, where that context is.
- **The channel has the name of the event.** `billing.v1.invoice_paid`, unless the project says another.

```mermaid
flowchart LR
    Feature["A Feature<br/>saves, and records InvoicePaid"] --> Publisher
    Publisher --> Queue["FastStreamQueue<br/>JSON, envelope, channel, key"]
    Queue --> Broker[("Kafka · RabbitMQ · Redis · NATS")]
    Broker --> Accounting["accounting<br/>subscribe(broker, ...)"]
    Broker --> Sales["sales<br/>subscribe(broker, ...)"]
```

## Executable example

### Who listens

```python
import asyncio
from dataclasses import dataclass

from sincpro_framework import Feature, BoundedContext
from sincpro_framework.ddd.events import DomainEvent


@dataclass(kw_only=True)
class InvoicePaid(DomainEvent):
    name = "billing.v1.invoice_paid"
    amount: int = 0


accounting = BoundedContext("accounting", log_after_execution=False)
booked: list[int] = []


@accounting.feature(InvoicePaid)
class BookPayment(Feature):
    def execute(self, dto: InvoicePaid) -> None:
        booked.append(dto.amount)
```

```python
from faststream.kafka import KafkaBroker, TestKafkaBroker

from sincpro_framework.event_driven import Publisher, Subscriber
from sincpro_framework.entrypoints import subscribe
from sincpro_framework.event_driven.adapters.faststream import FastStreamQueue, keyed_by_partition

broker = KafkaBroker("kafka:9092")
channels = subscribe(broker, Subscriber(accounting))
assert channels == ["billing.v1.invoice_paid"]
```

### Publish from a program that is not asynchronous

```python
async def a_synchronous_service() -> None:
    async with TestKafkaBroker(broker):                 # a real broker in a service
        queue = FastStreamQueue(broker, options_of=keyed_by_partition).start()
        publish = Publisher(queue).publish
        await asyncio.to_thread(publish, InvoicePaid(amount=120, entity_id="inv-1"))
        queue.stop()


asyncio.run(a_synchronous_service())
assert booked == [120]
```

### Publish from one that is

It is already in a loop and connected the broker itself, so the queue is not started:

```python
from sincpro_framework.event_driven import AsyncPublisher


async def an_async_service() -> None:
    async with TestKafkaBroker(broker):
        await AsyncPublisher(FastStreamQueue(broker)).publish(InvoicePaid(amount=80))


asyncio.run(an_async_service())
assert booked == [120, 80]
```

### Several events in one channel

They are told apart by a header, so each one still reaches whoever registered for it:

```python
shared = KafkaBroker("kafka:9092")
subscribe(shared, Subscriber(accounting), channel_of_name=lambda _name: "billing")


async def one_topic() -> None:
    async with TestKafkaBroker(shared):
        await FastStreamQueue(shared, channel_of=lambda _event: "billing").aput(InvoicePaid(amount=5))


asyncio.run(one_topic())
assert booked == [120, 80, 5]
```

## Reference

| Name | What it does |
|---|---|
| `FastStreamQueue(broker, source=...)` | The queue over any broker of FastStream. `source` is the name of this service in the envelope: what the other side checks with `producers=` |
| `channel_of=` | The channel of a message. By default, the name of its event |
| `options_of=keyed_by_partition` | What this broker takes and another does not. This one gives Kafka the key, which is the entity of the event, so what happens to one invoice arrives in order |
| `serializer=` | How the body is written. By default, the JSON of the event or of the DTO |
| `start()`, `stop()` | Its loop and the connection, where the process begins and ends |
| `Publisher(queue).publish(event)`, `await AsyncPublisher(queue).publish(event)` | Publish, and wait until the broker has it. If it does not take it, `ServiceUnavailableError` |
| `Publisher(queue, forwarding=True)` | Do not wait: it is held in line and sent when the broker comes back ([events](events.md)) |
| `subscribe(broker, Subscriber(accounting, ...))` | The events that those buses registered for, heard on that broker |

The extra is `sincpro-framework[faststream]`, and the driver is of the service: `faststream[kafka]`,
`faststream[rabbit]`, `faststream[redis]` or `faststream[nats]`. Amazon has queues of its own, `SnsQueue`, `SqsQueue`
and `EventBridgeQueue`, in `sincpro_framework.event_driven.adapters.aws` ([AWS](aws.md)).

## What it does not do

- **It does not tie the message to the transaction.** Publishing inside of a unit of work tells what may still be undone.
  An event that is recorded and [published on commit](events.md#record-and-publish) is stored with the record, and is
  sent again if it could not be.
- **It does not configure the broker.** Topics, partitions, exchanges, copies and how long a message lasts are of who
  runs it.
- **It does not promise one delivery.** A message may arrive twice. The [inbox](../entrypoints/queue.md#inbox) of the
  other side recognises it.

[Implementation](../../sincpro_framework/event_driven/adapters/faststream/queue.py) ·
[Tests](../../tests/event_driven/test_faststream.py) · [Events and publication](events.md) ·
[Queue entrypoint](../entrypoints/queue.md) · [AWS](aws.md)
