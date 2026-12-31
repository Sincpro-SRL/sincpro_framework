"""The two queues the framework ships against one surface: the sync one answers in the call,
the background one crosses to a worker that built its own subscriber."""

import json
import multiprocessing
import os
import signal

import pytest

from sincpro_framework import BoundedContext, Feature, exceptions
from sincpro_framework.event_driven import Publisher, Queue, Subscriber
from sincpro_framework.event_driven.adapters.background_queue import BackgroundQueue
from sincpro_framework.event_driven.adapters.sync_queue import SyncQueue
from tests.other_processes import PATIENCE_SECONDS, ended_by_itself

from .models import (
    CommandNotify,
    ContextSubscriber,
    FragileSubscriber,
    ReportingSubscriber,
    ResponseNotify,
    SharedContextSubscriber,
    TicketClosed,
    auditing_bus,
    context_table,
)


def test_both_queues_honour_the_surface(background_queue):
    assert isinstance(SyncQueue(Subscriber()), Queue)
    assert isinstance(background_queue, Queue)


def test_the_sync_queue_answers_in_the_call(sync_queue, heard):
    answers = sync_queue.put(TicketClosed(reason="now"))

    assert len(answers) == 2 and heard["support"] == ["now"]


def test_a_background_queue_delivers_to_both_buses_in_another_process(
    background_queue, answers
):
    """The smallest «do it in the background»: publish here, a Feature and an ApplicationService
    run there, each registered for the same event."""
    Publisher(background_queue).publish(TicketClosed(reason="from the parent"))

    delivered = {answers.get(timeout=30), answers.get(timeout=30)}

    assert delivered == {("feature", "from the parent"), ("app_service", "from the parent")}


def test_a_background_queue_stops_its_worker(background_queue):
    background_queue.stop()

    assert background_queue.process is None
    background_queue.stop()  # idempotent


def test_a_background_queue_cannot_answer_in_the_same_call(background_queue):
    with pytest.raises(exceptions.ProgrammingError, match="cannot answer in the same call"):
        Publisher(background_queue).publish(TicketClosed(reason="x"), ResponseNotify)


def test_who_hears_in_the_background_works_for_the_tenant_and_the_user_who_published(answers):
    """The incident: over a `SyncQueue` a listener knew whose work it was, and in the background it
    wrote for nobody. What a broker carries, this queue carries too."""
    queue = BackgroundQueue(ContextSubscriber(answers)).start()
    desk = BoundedContext("desk", log_after_execution=False)
    event = TicketClosed(reason="paid")
    try:
        with desk.context({"tenant_id": "acme", "user_id": "ana", "correlation_id": "req-7"}):
            Publisher(queue).publish(event)
        Publisher(queue).publish(TicketClosed(reason="by nobody"))
        first, second = answers.get(timeout=30), answers.get(timeout=30)
    finally:
        queue.stop()

    assert first == {
        "tenant_id": "acme",
        "user_id": "ana",
        "correlation_id": "req-7",
        "causation_id": event.id,
    }
    assert (second["tenant_id"], second["user_id"]) == (
        None,
        None,
    )  # nothing is left of the first


def test_who_hears_in_the_background_reads_the_context_of_the_publisher_through_their_store(
    answers, tmp_path
):
    """Two processes and one store: the listener reads the context itself and not a copy of what
    travelled — what the publisher writes on it once the event is gone included."""
    url = f"sqlite:///{tmp_path / 'context.sqlite3'}"
    told = multiprocessing.get_context("spawn").Queue()
    desk = BoundedContext("desk-shared-context", log_after_execution=False)
    desk.store_context_in(context_table(url))
    queue = BackgroundQueue(SharedContextSubscriber(url, told, answers)).start()

    @desk.feature(CommandNotify)
    class CloseTicket(Feature):
        def execute(self, dto: CommandNotify) -> ResponseNotify:
            Publisher(queue).publish(TicketClosed(reason=dto.text))
            self.context["approved_by"] = "ana"
            told.put("written")
            return ResponseNotify(sent=dto.text)

    try:
        with desk.context({"tenant_id": "acme"}):
            desk(CommandNotify(text="paid"))
        read = answers.get(timeout=30)
    finally:
        queue.stop()

    assert read == ("acme", "ana")


def test_a_background_worker_survives_a_subscriber_that_raises(answers):
    """One failing bus must not end the worker: the events after it are still delivered."""
    queue = BackgroundQueue(FragileSubscriber(answers)).start()
    try:
        Publisher(queue).publish(TicketClosed(reason="first"))
        Publisher(queue).publish(TicketClosed(reason="second"))
        delivered = {answers.get(timeout=30), answers.get(timeout=30)}
    finally:
        queue.stop()

    assert delivered == {"first", "second"}


def test_the_trace_rides_beside_the_event_across_the_process_boundary():
    """A worker that started a fresh trace would leave the chain in two unrelated pieces in
    whatever collects them. The producer's `traceparent` travels in the envelope, and the
    consumer adopts it before handing the event to its buses.

    The span is built by hand rather than started from a tracer: a `TracerProvider` can only be
    configured once per process and belongs to another suite, and what is under test here is
    the carrier, not the SDK.
    """
    from opentelemetry import context, trace
    from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags

    from sincpro_framework.observability.tracing.propagation import (
        trace_carrier,
        within_trace,
    )

    published_under = 0x4BF92F3577B34DA6A3CE929D0E0E4736
    token = context.attach(
        trace.set_span_in_context(
            NonRecordingSpan(
                SpanContext(
                    trace_id=published_under,
                    span_id=0x00F067AA0BA902B7,
                    is_remote=False,
                    trace_flags=TraceFlags(TraceFlags.SAMPLED),
                )
            )
        )
    )
    try:
        carrier = trace_carrier()  # what `put` sends beside the payload
    finally:
        context.detach(token)

    assert carrier["traceparent"].startswith("00-4bf92f3577b34da6a3ce929d0e0e4736-")

    # The worker: nothing is current until the carrier is adopted, and then the same trace is.
    assert trace.get_current_span().get_span_context().trace_id != published_under
    with within_trace(carrier):
        assert trace.get_current_span().get_span_context().trace_id == published_under
    assert trace.get_current_span().get_span_context().trace_id != published_under


def test_without_a_trace_or_a_carrier_nothing_breaks():
    from sincpro_framework.observability.tracing.propagation import (
        trace_carrier,
        within_trace,
    )

    with within_trace(trace_carrier()):  # no span running: an empty carrier, a plain block
        pass
    with within_trace({}):
        pass


def test_put_is_what_actually_sends_the_trace(background_queue):
    """What `put` hands over, read straight off the inbox: two parts, and the second is
    the trace. Asserting on the helpers alone would not catch a `put` that stopped calling
    them."""
    from opentelemetry import context, trace
    from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags

    token = context.attach(
        trace.set_span_in_context(
            NonRecordingSpan(
                SpanContext(
                    trace_id=0x4BF92F3577B34DA6A3CE929D0E0E4736,
                    span_id=0x00F067AA0BA902B7,
                    is_remote=False,
                    trace_flags=TraceFlags(TraceFlags.SAMPLED),
                )
            )
        )
    )
    try:
        background_queue.put(TicketClosed(reason="traced"))
    finally:
        context.detach(token)

    raw, carrier = background_queue.inbox.get(timeout=30)
    written = json.loads(raw)

    assert written["name"] == "TicketClosed" and written["reason"] == "traced"
    assert carrier["traceparent"].startswith("00-4bf92f3577b34da6a3ce929d0e0e4736-")


# --- wiring mistakes are refused where they are made ---------------------------------------


def test_a_queue_that_was_never_started_refuses_rather_than_swallowing(heard):
    """`inbox.put` accepts whatever it is handed whether or not a worker was spawned. A
    process that publishes without `start()` — a CLI run, a test, a notebook — enqueued every
    event into a queue nobody reads and said nothing at all. A fact that was supposed to leave
    the process and did not is worse than a refusal."""
    queue = BackgroundQueue(ReportingSubscriber(multiprocessing.get_context("spawn").Queue()))
    assert queue.process is None

    with pytest.raises(exceptions.ProgrammingError, match="never started"):
        queue.put(TicketClosed(reason="stale"))


def test_the_background_queue_refuses_a_subscriber_that_was_already_built():
    """The worker is another interpreter and a bus cannot be sent to it — it holds context
    variables that do not pickle. Handed one anyway, the failure used to come out of
    `multiprocessing` as `cannot pickle '_contextvars.ContextVar' object`, from a stack that
    names nothing the caller wrote."""
    with pytest.raises(exceptions.ProgrammingError, match="builds a Subscriber"):
        BackgroundQueue(Subscriber(auditing_bus([])))  # type: ignore[arg-type]

    with pytest.raises(exceptions.ProgrammingError, match="not callable"):
        BackgroundQueue("not a factory")  # type: ignore[arg-type]


def test_the_sync_queue_refuses_what_it_cannot_use():
    with pytest.raises(exceptions.ProgrammingError, match="neither"):
        SyncQueue(42)  # type: ignore[arg-type]


def test_the_sync_queue_takes_a_function_and_builds_it_on_the_first_publish(heard):
    """The wiring knot a bus forces: a queue needs a subscriber, a subscriber needs the buses,
    and a bus needs the publisher the queue is behind. Handing over a function cuts it — the
    queue is built before a single bus exists, and nothing is asked for until somebody
    publishes."""
    built: list[int] = []
    buses: list[BoundedContext] = []

    def build_subscriber() -> Subscriber:
        built.append(1)
        return Subscriber(*buses)

    queue = SyncQueue(build_subscriber)  # before any bus exists
    assert built == []

    buses.append(auditing_bus(heard["audit"]))
    Publisher(queue).publish(TicketClosed(reason="stale"))

    assert built == [1]  # built on the first publish
    assert heard["audit"] == ["audited stale"]

    Publisher(queue).publish(TicketClosed(reason="again"))
    assert built == [1]  # and kept


def test_a_background_queue_starts_once(background_queue):
    with pytest.raises(exceptions.ProgrammingError, match="already started"):
        background_queue.start()


def test_a_background_queue_whose_worker_died_refuses_what_is_published(background_queue):
    """The inbox would take the event and nobody would ever read it: the refusal says so where
    the event was published."""
    background_queue.process.terminate()
    background_queue.process.join(5)

    with pytest.raises(exceptions.ProgrammingError, match="no longer running"):
        Publisher(background_queue).publish(TicketClosed(reason="lost"))


def test_ctrl_c_in_a_terminal_leaves_the_worker_to_its_service(background_queue, answers):
    """The terminal signals every process it started: the worker goes on delivering until the
    service, which got the same Ctrl+C, stops the queue."""
    publisher = Publisher(background_queue)
    publisher.publish(TicketClosed(reason="before"))
    delivered = [answers.get(timeout=PATIENCE_SECONDS) for _ in range(2)]

    os.kill(background_queue.process.pid, signal.SIGINT)
    publisher.publish(TicketClosed(reason="after"))
    delivered += [answers.get(timeout=PATIENCE_SECONDS) for _ in range(2)]

    assert {reason for _, reason in delivered} == {"before", "after"}


def serve_a_queue_until_killed(answers: "multiprocessing.Queue") -> None:
    """A service with its worker beside it, in a process of its own: what a test may kill."""
    queue = BackgroundQueue(ReportingSubscriber(answers)).start()
    answers.put(queue.process.pid)
    signal.pause()


def test_a_service_killed_leaves_no_worker_behind(answers):
    """Nobody is left to stop it, and nothing would ever reach its inbox again."""
    service = multiprocessing.get_context("spawn").Process(
        target=serve_a_queue_until_killed, args=(answers,)
    )
    service.start()
    try:
        worker = answers.get(timeout=PATIENCE_SECONDS)
    finally:
        service.kill()
        service.join()

    assert ended_by_itself(worker)


def test_an_event_published_under_its_class_name_is_warned_about_once():
    from dataclasses import dataclass

    from structlog.testing import capture_logs

    from sincpro_framework.ddd.events import DomainEvent

    @dataclass(kw_only=True)
    class Closed(DomainEvent):
        pass

    @dataclass(kw_only=True)
    class Reopened(DomainEvent):
        name = "support.ticket.reopened"

    publisher = Publisher(SyncQueue(Subscriber()))

    with capture_logs() as logs:
        publisher.publish(Closed())
        publisher.publish(Closed())
        publisher.publish(Reopened())

    warned = [one["event"] for one in logs if one["log_level"] == "warning"]
    assert len(warned) == 1 and warned[0].startswith(
        "Closed is published under its class name"
    )


def test_the_async_publisher_shares_what_was_already_warned_about():
    import asyncio
    from dataclasses import dataclass

    from structlog.testing import capture_logs

    from sincpro_framework.ddd.events import DomainEvent

    @dataclass(kw_only=True)
    class Reopened(DomainEvent):
        pass

    publisher = Publisher(SyncQueue(Subscriber()))

    async def twice() -> None:
        await publisher.get_async_publisher().publish(Reopened())
        await publisher.get_async_publisher().publish(Reopened())

    with capture_logs() as logs:
        asyncio.run(twice())
        publisher.publish(Reopened())

    assert len([one for one in logs if one["log_level"] == "warning"]) == 1
