# Deliver events over a broker

A transport adapter connects Sincpro application messages to a broker. FastStream adapters supply broker-specific integration for the configured transport. Sender and receiver must agree on subjects, message identity and routing.

## Where does delivery end?

A publisher can hand a message to a broker while its consumer is offline. This permits the two services to run independently, but introduces a gap between accepting a message and applying its business effect. Trace publication, receipt and acknowledgement separately when diagnosing a delayed update.

Keep business delivery requirements independent of a particular broker. Decide when a message becomes durable, when it may be acknowledged and what a duplicate delivery means for the consuming handler. See [event publication](events.md) and [queue entrypoints](../entrypoints/queue.md).

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### The contexts, as always

```python
import asyncio
from dataclasses import dataclass

from sincpro_framework import Feature, UseFramework
from sincpro_framework.ddd.events import DomainEvent


@dataclass(kw_only=True)
class InvoicePaid(DomainEvent):
    name = "billing.v1.invoice_paid"
    amount: int = 0


accounting = UseFramework("accounting", log_after_execution=False)
booked: list[int] = []


@accounting.feature(InvoicePaid)
class BookPayment(Feature):
    def execute(self, dto: InvoicePaid) -> None:
        booked.append(dto.amount)
```

### Listening: the buses say what they hear

```python
from faststream.kafka import KafkaBroker, TestKafkaBroker

from sincpro_framework.event_driven import Publisher, Subscriber
from sincpro_framework.entrypoints import subscribe
from sincpro_framework.event_driven.adapters.faststream import FastStreamQueue, keyed_by_partition

broker = KafkaBroker("kafka:9092")
channels = subscribe(broker, Subscriber(accounting))
assert channels == ["billing.v1.invoice_paid"]
```

### Sending: synchronous code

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

### Sending: async code

```python
from sincpro_framework.event_driven import AsyncPublisher


async def an_async_service() -> None:
    async with TestKafkaBroker(broker):
        await AsyncPublisher(FastStreamQueue(broker)).publish(InvoicePaid(amount=80))


asyncio.run(an_async_service())
assert booked == [120, 80]
```

### Channels are yours to name

```python
shared = KafkaBroker("kafka:9092")
subscribe(shared, Subscriber(accounting), channel_of_name=lambda _name: "billing")


async def one_topic() -> None:
    async with TestKafkaBroker(shared):
        await FastStreamQueue(shared, channel_of=lambda _event: "billing").aput(InvoicePaid(amount=5))


asyncio.run(one_topic())
assert booked == [120, 80, 5]
```
