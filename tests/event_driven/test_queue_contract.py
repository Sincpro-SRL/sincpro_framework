"""Every queue owes a listener the same event, flow and execution chain — in this process or across a
broker."""

import asyncio
from collections.abc import Callable

import pytest

from sincpro_framework.event_driven import Queue, Subscriber
from sincpro_framework.event_driven.adapters.sync_queue import SyncQueue
from sincpro_framework.test_environment.unit import QueueContract


class TestSyncQueue(QueueContract):
    def delivered(self, subscriber: Subscriber, publish: Callable[[Queue], None]) -> None:
        publish(SyncQueue(subscriber))


class TestFastStreamQueueOverRabbit(QueueContract):
    def delivered(self, subscriber: Subscriber, publish: Callable[[Queue], None]) -> None:
        rabbit = pytest.importorskip("faststream.rabbit")
        from sincpro_framework.entrypoints import subscribe
        from sincpro_framework.event_driven.adapters.faststream import FastStreamQueue

        broker = rabbit.RabbitBroker()
        subscribe(broker, subscriber)

        async def scenario() -> None:
            async with rabbit.TestRabbitBroker(broker):
                queue = FastStreamQueue(broker).start()
                await asyncio.to_thread(publish, queue)
                queue.stop()

        asyncio.run(scenario())
