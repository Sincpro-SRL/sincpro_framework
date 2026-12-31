"""A consumer that shares its context store with the producer works in the producer's own context: what is
written on it after the message is gone is read, on a queue of this system's own (`trust_context`) as on any
other.

The incident: on a trusted queue the consumer read a copy of what travelled, and never what the producer wrote
next.
"""

import asyncio
from dataclasses import dataclass
from typing import Any

import pytest
from faststream.kafka import KafkaBroker, TestKafkaBroker

from sincpro_framework import BoundedContext, DataTransferObject, Feature
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.ddd import DomainEvent
from sincpro_framework.entrypoints import QueueGateway
from sincpro_framework.entrypoints.adapters.queue import QueueOptions
from sincpro_framework.event_driven import Envelope


@dataclass(kw_only=True)
class InvoicePaid(DomainEvent):
    name = "billing.v1.invoice_paid"


class CommandPay(DataTransferObject):
    number: str


@pytest.mark.parametrize("trust_context", [False, True])
def test_the_consumer_reads_the_producer_s_context_through_their_store(
    trust_context: bool,
) -> None:
    store = InMemoryContexts()
    sent: list[tuple[str, dict[str, str]]] = []
    read: list[dict[str, Any]] = []
    billing = BoundedContext("queue-shared-billing", log_after_execution=False)
    accounting = BoundedContext("queue-shared-accounting", log_after_execution=False)
    billing.store_context_in(store)
    accounting.store_context_in(store)

    @billing.feature(CommandPay)
    class Pay(Feature):
        def execute(self, dto: CommandPay) -> None:
            event = InvoicePaid(entity_id=dto.number)
            sent.append((event.as_json(), Envelope.headers_for(event)))
            self.context["approved_by"] = "ana"

    @accounting.feature(InvoicePaid)
    class BookPayment(Feature):
        def execute(self, dto: InvoicePaid) -> None:
            read.append(
                {
                    name: self.context.get(name)
                    for name in ("tenant_id", "user_id", "approved_by")
                }
            )

    with billing.context({"tenant_id": "acme", "user_id": "ana"}):
        billing(CommandPay(number="F-1"))

    async def deliver() -> None:
        broker = KafkaBroker("kafka:9092")
        options = QueueOptions(trust_context=trust_context)
        QueueGateway(broker, [accounting], options=options).build()
        async with TestKafkaBroker(broker) as connected:
            [(body, headers)] = sent
            await connected.publish(body.encode(), InvoicePaid.name, headers=headers)

    asyncio.run(deliver())

    assert read == [{"tenant_id": "acme", "user_id": "ana", "approved_by": "ana"}]
