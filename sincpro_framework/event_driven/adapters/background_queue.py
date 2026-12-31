"""`BackgroundQueue`: another process consumes — a `multiprocessing.Queue` and a worker it
spawned, which builds its own subscriber because a bus does not cross a process.

    queue = BackgroundQueue(build_subscriber).start()

The event crosses as it does over a broker: its JSON and its `Envelope` — the trace, the chain and
the context of whoever published it —, so a listener there knows the tenant and the user it works for.
What the two processes share beyond the message is what both are composed with: a store on Redis, a
database.

**Not durable.** What is in the queue when the process dies is gone. A fact that must survive a
crash is stored by the repository in the transaction of the change — its event table says whether
it went out.
"""

import json
import multiprocessing
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from sincpro_framework import exceptions
from sincpro_framework.context import EntrypointKind, carrying
from sincpro_framework.ddd.events import DomainEvent
from sincpro_framework.ddd.events.domain_event import NAME
from sincpro_framework.event_driven.domain.envelope import Envelope
from sincpro_framework.event_driven.domain.subscribes import Subscribes
from sincpro_framework.infrastructure.child_process import ends_with_its_service
from sincpro_framework.observability import process, within_trace
from sincpro_framework.sincpro_logger import logger

STOP: tuple[str, dict[str, str]] = ("", {})
"""What `stop()` puts in so the worker returns. The same two parts every event travels in — its
JSON and its headers — so the consumer unpacks one shape and nothing else."""


def _consume(inbox: Any, build_subscriber: Callable[[], Subscribes]) -> None:
    """The worker: its own subscriber, one message at a time, until told to stop — by `stop()`,
    or because its service is gone. Either way what was already in the inbox is delivered first.
    """

    def finish() -> None:
        """What `stop()` puts in, once nobody is left to call it."""
        inbox.put(STOP)

    ends_with_its_service(finish)
    subscriber = build_subscriber()
    while True:
        raw, headers = inbox.get()
        if (raw, headers) == STOP:
            return
        written = json.loads(raw)
        name = written.get(NAME, "")
        event_type = subscriber.event_type(name)
        if event_type is None:
            logger.debug(f"event {name} {written.get('id')}: no bus of the worker answers it")
            continue
        try:
            event = event_type.from_json(written)
        except ValidationError as error:
            logger.error(
                f"event {name} {written.get('id')} does not fit {event_type.__name__} in "
                f"the background worker and is not delivered: {error}"
            )
            process.record_error(error, layer="events")
            continue
        envelope = Envelope.of(headers)
        carried = envelope.carried_context(headers)
        try:
            with within_trace(envelope.carrier()), carrying(carried, EntrypointKind.QUEUE):
                subscriber.handle(event)
        except Exception as error:  # noqa: BLE001 - one event failing must not end the worker
            if not process.was_reported(error):
                logger.exception(f"event {name} failed in the background worker")
            process.record_error(error, layer="events")


class BackgroundQueue:
    """Another process consumes: `start()` spawns it with the subscriber `build_subscriber`
    answers, `put` hands the event over and returns, `stop()` lets it finish and waits.

        def build_subscriber() -> Subscriber:      # a module-level function: it runs in the child
            return Subscriber(planning, assurance)

        queue = BackgroundQueue(build_subscriber).start()
        Publisher(queue).publish(event)
        queue.stop()
    """

    def __init__(self, build_subscriber: Callable[[], Subscribes]) -> None:
        """The worker starts a fresh interpreter, so what `build_subscriber()` builds — engines,
        pools, sessions — is its own. It is never a fork of this process: the worker would inherit
        its open connections, and a database forbids two processes on one.

            BackgroundQueue(build_subscriber)      ->  an empty inbox, no worker
            BackgroundQueue(Subscriber(planning))
                ->  raises ProgrammingError("… Subscriber is not callable …")

        Nothing is spawned here — `start()` does it.
        """
        if not callable(build_subscriber):
            raise exceptions.ProgrammingError(
                f"BackgroundQueue takes a function that builds a Subscriber; "
                f"{type(build_subscriber).__name__} is not callable. The worker is another "
                "interpreter, and a bus cannot be sent to it — it holds context variables that "
                "cannot be pickled. Hand over a module-level function and it will build its own "
                "there"
            )
        self.build_subscriber = build_subscriber
        self._multiprocessing: Any = multiprocessing.get_context("spawn")
        self.inbox: Any = self._multiprocessing.Queue()
        self.process: Any = None

    def start(self) -> "BackgroundQueue":
        """Spawns the worker — once: a second worker on the same inbox would leave the first
        without a `stop()` that reaches it.

            queue = BackgroundQueue(build_subscriber).start()   ->  queue, its worker alive
            queue.start()
                ->  raises ProgrammingError("this BackgroundQueue was already started: …")
            queue.stop(); queue.start()                         ->  a new worker, same inbox

        The worker never outlives the process that spawned it, killed or not, and leaves Ctrl+C
        to it (`ends_with_its_service`).
        """
        if self.process is not None:
            raise exceptions.ProgrammingError(
                "this BackgroundQueue was already started: call stop() before starting it again"
            )
        self.process = self._multiprocessing.Process(
            target=_consume, args=(self.inbox, self.build_subscriber), daemon=True
        )
        self.process.start()
        return self

    def put(self, event: DomainEvent) -> None:
        """The event as its own JSON (`DomainEvent.as_json`, its `name` included), and the headers
        of its `Envelope` — the trace, the chain and the context it was published in —, over to the
        worker.

        **Refused when nobody is on the other end** — never started, or its worker died. The
        inbox accepts whatever it is handed whether or not a worker reads it, so a fact that was
        supposed to leave the process would wait for nobody and say nothing; a refusal says
        it where it was published.

            queue.put(InvoicePaid(…))    ->  None — ('{"name": "billing.InvoicePaid", …}',
                                             {"sincpro-context": '{"tenant_id": "acme"}', …})
                                             in the inbox
            # never started  ->  raises ProgrammingError("… never started: call start() …")
            # worker died    ->  raises ProgrammingError("… (exit code 1): …")

        It returns once the event is in the inbox — never when the worker handled it.
        """
        if self.process is None:
            raise exceptions.ProgrammingError(
                f"{event.name} was published to a BackgroundQueue that was never started: "
                "call start() where the process begins and stop() where it ends, or use a "
                "SyncQueue where the work is in-process"
            )
        if not self.process.is_alive():
            raise exceptions.ProgrammingError(
                f"{event.name} was published to a BackgroundQueue whose worker is no longer "
                f"running (exit code {self.process.exitcode}): it would wait in the inbox for "
                "nobody — see the worker's log, then stop() and start() it again"
            )
        self.inbox.put((event.as_json(), Envelope.headers_for(event)))

    async def aput(self, event: DomainEvent) -> None:
        """`put` — handing over to the inbox does not wait for the worker."""
        self.put(event)

    def stop(self, timeout: float | None = 10.0) -> None:
        """Let the worker finish what is in the inbox, and wait for it.

        Context: the stop marker goes in behind every event already put, so a clean stop
        delivers them all; `timeout` bounds the wait for a worker stuck on one. Calling it on
        a queue never started, or already stopped, does nothing.

            queue.stop()              ->  None, every event put before it delivered
            queue.stop(timeout=2.0)   # worker stuck on one event  ->  terminated after 2 s
            queue.stop()              # again                       ->  None, nothing to do

        1. Not started: nothing to do.
        2. `STOP` is put in the inbox and the worker is joined for up to `timeout` seconds.
        3. Still alive: it is terminated, and joined one more second.
        Final: the queue forgets its worker — `start()` may spawn a new one.
        """
        if self.process is None:
            return
        self.inbox.put(STOP)
        self.process.join(timeout)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(1)
        self.process = None
