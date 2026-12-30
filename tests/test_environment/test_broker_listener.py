"""A listener on RabbitMQ with a queue of its own hears what a service publishes on the exchange
without taking it from the service's queue."""

import asyncio

from faststream.rabbit import RabbitBroker, RabbitQueue, TestRabbitBroker

from sincpro_framework.test_environment.adapters.broker_listener import BrokerListener


def test_a_queue_of_its_own_hears_what_the_service_also_receives():
    broker = RabbitBroker()
    received: list[str] = []

    @broker.subscriber(
        RabbitQueue("service", routing_key="payments.PaymentApproved"), exchange="payments"
    )
    async def service(body: str) -> None:
        received.append(body)

    listener = BrokerListener(
        broker,
        [RabbitQueue("tests", routing_key="payments.PaymentApproved")],
        {"exchange": "payments"},
    )

    async def publishing() -> None:
        async with TestRabbitBroker(broker):
            await broker.publish(
                "P-1", routing_key="payments.PaymentApproved", exchange="payments"
            )

    asyncio.run(publishing())

    (heard,) = listener.heard()
    assert (heard.channel, heard.body, received) == ("tests", b"P-1", ["P-1"])
