"""`QueueContract`: what every `Queue` owes a listener — the same event, the same flow, the same
execution chain, whether it ran in this process or crossed a broker — as a test class to inherit.

    class TestRabbitQueue(QueueContract):
        def delivered(self, subscriber, publish):
            broker = RabbitBroker()
            subscribe(broker, subscriber)

            async def scenario():
                async with TestRabbitBroker(broker):
                    queue = FastStreamQueue(broker).start()
                    await asyncio.to_thread(publish, queue)
                    queue.stop()

            asyncio.run(scenario())

    class TestSyncQueue(QueueContract):
        def delivered(self, subscriber, publish):
            publish(SyncQueue(subscriber))

`delivered` opens a queue whose messages reach `subscriber`, calls `publish` with it from
synchronous code, and returns once what was published was heard. Nothing here imports pytest.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sincpro_framework.bounded_context import BoundedContext
from sincpro_framework.ddd.events import DomainEvent
from sincpro_framework.event_driven.domain.queue import Queue
from sincpro_framework.event_driven.entrypoint.publisher import Publisher
from sincpro_framework.event_driven.entrypoint.subscriber import Subscriber
from sincpro_framework.sincpro_abstractions import DataTransferObject, Feature


@dataclass(kw_only=True)
class ContractInvoicePaid(DomainEvent):
    """The event the contract publishes — named for the wire, with a value of each kind."""

    name = "sincpro.contract.invoice.paid"
    number: str
    amount: int
    lines: list[str]


class CommandContractPay(DataTransferObject):
    """What the publishing context is asked, to publish inside an execution of its own."""

    number: str


class QueueContract:
    """Inherit, answer `delivered`, and run with pytest."""

    def delivered(self, subscriber: Subscriber, publish: Callable[[Queue], None]) -> None:
        """Open a queue whose messages reach `subscriber`, call `publish` with it from
        synchronous code, and return once what was published was heard."""
        raise NotImplementedError("open a queue to the subscriber and publish through it")

    def _listening(self, name: str, heard: list[dict[str, Any]]) -> BoundedContext:
        """A context that hears the event and notes what reached it."""
        bounded_context = BoundedContext(name, log_after_execution=False)

        @bounded_context.feature(ContractInvoicePaid)
        class Heard(Feature):
            def execute(self, dto: ContractInvoicePaid) -> None:
                execution = self.context.execution
                heard.append(
                    {
                        "event": dto,
                        "tenant_id": self.context.get("tenant_id"),
                        "causation_id": execution.causation_id if execution else None,
                        "correlation_id": execution.correlation_id if execution else None,
                    }
                )

        return bounded_context

    def _publishing(self, queue: Queue, sent: list[dict[str, Any]]) -> BoundedContext:
        """A context that publishes the event inside an execution, noting what it sent."""
        bounded_context = BoundedContext("contract-publisher", log_after_execution=False)

        @bounded_context.feature(CommandContractPay)
        class Pay(Feature):
            def execute(self, dto: CommandContractPay) -> None:
                event = ContractInvoicePaid(number=dto.number, amount=1050, lines=["a", "b"])
                Publisher(queue).publish(event)
                execution = self.context.execution
                sent.append(
                    {
                        "execution_id": execution.execution_id if execution else None,
                        "correlation_id": execution.correlation_id if execution else None,
                    }
                )

        return bounded_context

    def test_an_event_reaches_every_context_that_hears_its_name_as_it_was_sent(self) -> None:
        """Each context that registered the name hears it once, its values as they were."""
        billing: list[dict[str, Any]] = []
        audit: list[dict[str, Any]] = []
        subscriber = Subscriber(
            self._listening("contract-billing", billing),
            self._listening("contract-audit", audit),
        )
        self.delivered(
            subscriber,
            lambda queue: Publisher(queue).publish(
                ContractInvoicePaid(number="F-1", amount=1050, lines=["a", "b"])
            ),
        )
        for heard in (billing, audit):
            if len(heard) != 1:
                raise AssertionError(f"heard {len(heard)} times, once expected")
            event = heard[0]["event"]
            if (event.number, event.amount, event.lines) != ("F-1", 1050, ["a", "b"]):
                raise AssertionError(f"the event arrived as {event!r}")

    def test_the_flow_and_the_execution_chain_arrive_with_the_event(self) -> None:
        """Published inside an execution: the listener reads the publisher's flow, its
        execution is caused by the event and in the publisher's flow — the event's too — and the
        event is caused by the publisher's execution."""
        heard: list[dict[str, Any]] = []
        sent: list[dict[str, Any]] = []
        subscriber = Subscriber(self._listening("contract-listener", heard))

        def publish(queue: Queue) -> None:
            publisher = self._publishing(queue, sent)
            with publisher.context({"tenant_id": "acme"}):
                publisher(CommandContractPay(number="F-2"))

        self.delivered(subscriber, publish)
        if len(heard) != 1 or len(sent) != 1:
            raise AssertionError(f"heard {len(heard)}, sent {len(sent)}: one each expected")
        arrived, published = heard[0], sent[0]
        if arrived["tenant_id"] != "acme":
            raise AssertionError(f"the flow arrived as tenant {arrived['tenant_id']!r}")
        if arrived["causation_id"] != arrived["event"].id:
            raise AssertionError("the listener's execution is not caused by the event")
        if arrived["event"].correlation_id != published["correlation_id"]:
            raise AssertionError(
                "the event arrived in another flow than the one it was sent in"
            )
        if arrived["correlation_id"] != published["correlation_id"]:
            raise AssertionError("the listener's execution is not in the publisher's flow")
        if arrived["event"].causation_id != published["execution_id"]:
            raise AssertionError("the event is not caused by the execution that published it")
