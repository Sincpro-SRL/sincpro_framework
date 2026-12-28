"""`BrokerListener`: a test's own ear on a broker — every message heard on the channels it names,
with its envelope, and a wait for the one a use case should have published.

    broker = RedisBroker(os.environ["SINCPRO_TEST_BROKER"])
    listener = BrokerListener(broker, ["payments.PaymentApproved"])
    queue = FastStreamQueue(broker).start()           # connected: the listener hears from now on

    heard = listener.wait_for("payments.PaymentApproved", correlation_id, timedelta(seconds=5))
    heard.body["amount"]                              # what the service published
    listener.heard(correlation_id)                    # everything under that correlation
    listener.forget()                                 # between tests
    queue.stop()

Context: the broker is FastStream's, built as the services build theirs, and the listener only
subscribes on it — it is connected and run by the framework's `FastStreamQueue`, which also lets
the test publish. A wait is a condition the subscriber notifies, never a loop that asks again:
it returns the moment the message arrives, or raises `TimeoutError` naming what was heard
instead.

Each channel is subscribed with `options` as FastStream takes them. Redis pub/sub and Kafka
without a group hand every listener every message; on a RabbitMQ or SQS queue the listener
competes with the service for each one, so give it a queue of its own, bound to the exchange
the service publishes on:

    own_queue = RabbitQueue("tests", routing_key="payments.PaymentApproved")
    BrokerListener(RabbitBroker(url), [own_queue], {"exchange": "payments"})
"""

import json
import threading
import time
from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Any

from sincpro_framework.event_driven import Envelope
from sincpro_framework.test_environment.domain.messages import HeardMessage


class BrokerListener:
    """The messages heard on a broker's channels, for a test that waits for one."""

    __test__ = False

    def __init__(
        self,
        broker: Any,
        channels: Sequence[Any],
        options: Mapping[str, Any] | None = None,
    ) -> None:
        """Subscribes to each channel on `broker` — before the broker starts, since a
        broker serves the subscribers it has when it connects. A channel is its name, or what
        FastStream takes for one: a `RabbitQueue`, a `StreamSub`."""
        self.broker = broker
        self.channels: list[Any] = list(channels)
        self.options: dict[str, Any] = dict(options or {})
        self._heard: list[HeardMessage] = []
        self._arrived = threading.Condition()
        for channel in self.channels:
            self._subscribe(channel)

    def _keep(self, channel: str, headers: Mapping[str, Any] | None, raw: bytes) -> None:
        """Keep what arrived and wake every wait."""
        try:
            body: Any = json.loads(raw)
        except ValueError:
            body = raw
        with self._arrived:
            self._heard.append(
                HeardMessage(channel=channel, envelope=Envelope.of(headers), body=body)
            )
            self._arrived.notify_all()

    def _subscribe(self, channel: Any) -> None:
        """One subscriber on `channel` that keeps every message as it came, under the channel's
        name."""
        from faststream import Context, StreamMessage

        listener = self
        name = str(getattr(channel, "name", channel))

        @self.broker.subscriber(channel, **self.options)
        async def heard(message: StreamMessage[Any] = Context("message")) -> None:
            listener._keep(name, message.headers, message.body)

    def heard(self, correlation_id: str | None = None) -> list[HeardMessage]:
        """What arrived so far, in order — under `correlation_id` only, when one is named."""
        with self._arrived:
            return [
                message
                for message in self._heard
                if correlation_id is None or message.envelope.correlationid == correlation_id
            ]

    def wait_for(
        self,
        name: str,
        correlation_id: str | None = None,
        timeout: timedelta = timedelta(seconds=5),
    ) -> HeardMessage:
        """The first message named `name` — under `correlation_id`, when one is named —
        returned the moment it arrives; `TimeoutError`, with what was heard, after `timeout`.

            listener.wait_for("payments.PaymentApproved", "c-41")   ->  HeardMessage(…)
            listener.wait_for("payments.PaymentRefused", "c-41")
                ->  TimeoutError: no payments.PaymentRefused under c-41 within 5.0 s; heard
                    under it: payments.PaymentApproved
        """
        deadline = time.monotonic() + timeout.total_seconds()
        with self._arrived:
            while True:
                for message in self._heard:
                    if message.envelope.type == name and (
                        correlation_id is None
                        or message.envelope.correlationid == correlation_id
                    ):
                        return message
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    names = [
                        str(message.envelope.type)
                        for message in self._heard
                        if correlation_id is None
                        or message.envelope.correlationid == correlation_id
                    ]
                    under = f" under {correlation_id}" if correlation_id else ""
                    raise TimeoutError(
                        f"no {name}{under} within {timeout.total_seconds()} s; heard{under}: "
                        f"{', '.join(names) or 'nothing'}"
                    )
                self._arrived.wait(remaining)

    def forget(self) -> None:
        """Nothing heard — where the next test starts from."""
        with self._arrived:
            self._heard.clear()
