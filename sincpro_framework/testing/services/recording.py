"""`FlowRecorder`: every use case of every bus of the process, recorded by correlation, with
what the cache, the idempotency and every other measured component did inside it, the SQL it
ran and what it logged.

    recorder = FlowRecorder()
    with recorder.recording():
        payments(CommandPayMonthlyDues(...))
    recorder.flow()                       everything recorded
    recorder.flow("c-0192a1…")            one request — the `x-correlation-id` it carried
    recorder.wait_for("CommandConfirm", "c-0192a1…", timedelta(seconds=5))    the step, once it ends
    recorder.watch(database.engine)       the SQL each step runs there, on its step
    recorder.ignore(bus)                  a bus that is no part of the service: none of its steps

Context: built on what every bus already announces, with no instrumentation of its own and no
OpenTelemetry: the process's start, completion and failure listeners — every use case of every
bus — and the process's metrics recorder, through which the cache's and the idempotency's
outcomes already go. Each measurement is given to the use case running in its thread, read from
the execution context. The recorder that was in place before keeps receiving every
measurement: a service recording its flows still exports its metrics. The logs the same way: a
processor at the head of structlog's chain hands each line to the step running, and passes it on
as it came. A line the logger's level filters is never seen — the step has what the service
would have printed. The SQL from SQLAlchemy's own cursor events on the engines it is told to
watch; SQLAlchemy is an extra, so it is imported only by `watch`.
"""

import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Generator, Mapping, MutableMapping
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from sincpro_framework.bus_pipeline.incomes.listeners import start_listeners
from sincpro_framework.bus_pipeline.outcomes.listeners import (
    completion_listeners,
    failure_listeners,
)
from sincpro_framework.context import use_context
from sincpro_framework.observability.metrics import Instrument, Recorder, metrics
from sincpro_framework.testing.domain import exceptions
from sincpro_framework.testing.domain.flows import (
    FlowCall,
    FlowLog,
    FlowRecord,
    FlowStatement,
    FlowStep,
    StepOutcome,
)
from sincpro_framework.testing.domain.json_values import json_values

CACHE_OUTCOMES = "sincpro.cache.outcomes"
IDEMPOTENCY_OUTCOMES = "sincpro.idempotency.outcomes"
USE_CASE_DURATION = "sincpro.use_case.duration"
"""Measured when a use case ends, however it does: that the step is over, not a measurement of
its own."""
BUS_IDENTITY = "sincpro.context.info"
"""Measured for every bus: which one a step is of, it says already."""
ANNOUNCED_WITHIN = 0.25
"""How many seconds after a use case is over its end is announced, at most: it is the next thing
its thread does. One that nobody announced by then had its error answered by an error handler."""
STATEMENTS_STARTED = "sincpro_testing_statements_started"
"""Where a connection keeps when each of its open statements started — a list, because
SQLAlchemy can run a statement inside another on the same connection."""


def _running_execution_id() -> str:
    """The execution running in this thread — empty outside a use case."""
    try:
        execution = use_context().execution
    except Exception:
        return ""
    return execution.execution_id if execution is not None else ""


class _Attributing(Recorder):
    """The process's metrics recorder while flows are recorded: each measurement to the step
    running in its thread, and to the recorder that was there before."""

    def __init__(self, recorder: "FlowRecorder", before: Recorder | None) -> None:
        self.recorder = recorder
        self.before = before

    def _attributed(
        self, instrument: Instrument, value: float, labels: Mapping[str, str]
    ) -> None:
        """The measurement on the step running now — as a cache or idempotency outcome, or
        as itself; nothing outside a use case."""
        step = self.recorder.step(_running_execution_id())
        if step is None or instrument.name == BUS_IDENTITY:
            return
        if instrument.name == USE_CASE_DURATION:
            self.recorder.left(step)
            return
        namespace = labels.get("sincpro.namespace", "-")
        outcome = labels.get("sincpro.outcome", "")
        if instrument.name == CACHE_OUTCOMES:
            step.cache.append((namespace, outcome))
        elif instrument.name == IDEMPOTENCY_OUTCOMES:
            step.idempotency.append((namespace, outcome))
        else:
            step.measured.append((instrument.name, dict(labels), value))
            step.units[instrument.name] = instrument.unit

    def add(self, instrument: Instrument, value: float, labels: Mapping[str, str]) -> None:
        self._attributed(instrument, value, labels)
        if self.before is not None:
            self.before.add(instrument, value, labels)

    def record(self, instrument: Instrument, value: float, labels: Mapping[str, str]) -> None:
        self._attributed(instrument, value, labels)
        if self.before is not None:
            self.before.record(instrument, value, labels)


class FlowRecorder:
    """The flows of the process, kept by correlation — the last `keep` of them."""

    def __init__(
        self,
        keep: int = 1000,
        records: Callable[[str], bool] | None = None,
        changed: Callable[[FlowStep], None] | None = None,
    ) -> None:
        """Nothing recorded yet. `keep` bounds what a long-running service holds: the oldest
        correlation is forgotten when a newer one would make more. `records` says which
        correlations are recorded — every one when it is not given —, and `changed` is told of
        each step when it starts, when it is over and when its end is announced."""
        self.keep = keep
        self.records = records
        self.changed = changed
        self._lock = threading.Lock()
        self._ended = threading.Condition(self._lock)
        self._ignored: set[str] = set()
        self._flows: OrderedDict[str, list[FlowStep]] = OrderedDict()
        self._steps: dict[str, FlowStep] = {}
        self._left: dict[str, float] = {}
        self._before: Recorder | None = None
        self._processors: list[Any] = []
        self._watched: list[Any] = []
        self._recording = False

    def step(self, execution_id: str) -> FlowStep | None:
        """The step of an execution — `None` when it was not recorded."""
        return self._steps.get(execution_id)

    def is_recording_this_execution(self) -> bool:
        """Whether a call made now, in this thread, would be written on a step."""
        return self._recording and self.step(_running_execution_id()) is not None

    def _tell(self, step: FlowStep) -> None:
        if self.changed is not None:
            self.changed(step)

    def called(
        self, dependency: str, method: str, arguments: dict[str, Any]
    ) -> FlowCall | None:
        """A call on a watched dependency, on the step running in this thread — answered, so
        what it answers or raises is written on it; `None` outside a use case, or while the
        recorder is stopped."""
        step = self.step(_running_execution_id()) if self._recording else None
        if step is None:
            return None
        call = FlowCall(dependency, method, arguments)
        step.calls.append(call)
        return call

    def _started(self, event: Any) -> None:
        """A use case began: its step, under its correlation — the caller read from the
        execution context, which the event does not carry."""
        if event.bus in self._ignored:
            return
        if self.records is not None and not self.records(
            event.correlation_id or event.execution_id
        ):
            return
        try:
            execution = use_context().execution
        except Exception:
            execution = None
        caller = execution.causation_id if execution is not None else None
        step = FlowStep(
            use_case=event.use_case,
            bus=event.bus,
            level=event.level,
            execution_id=event.execution_id,
            causation_id=caller,
            correlation_id=event.correlation_id or event.execution_id,
            command=event.dto,
            context=dict(event.context),
            started_at=datetime.now(UTC),
        )
        with self._lock:
            flow = self._flows.setdefault(step.correlation_id, [])
            self._flows.move_to_end(step.correlation_id)
            flow.append(step)
            self._steps[step.execution_id] = step
            while len(self._flows) > self.keep:
                _, forgotten = self._flows.popitem(last=False)
                for one in forgotten:
                    self._steps.pop(one.execution_id, None)
                    self._left.pop(one.execution_id, None)
        self._tell(step)

    def left(self, step: FlowStep) -> None:
        """The use case of `step` is over. How it ended is announced after: its answer by itself,
        a failure once, by the step it started in. Its context is read here, for a caller the
        failure went through is announced by nobody, and who runs it is known after it starts.
        """
        step.context = {**step.context, **use_context().flow()}
        self._left[step.execution_id] = time.monotonic()
        self._tell(step)

    def is_over(self, step: FlowStep) -> bool:
        """Whether the use case of `step` is over, its end announced or not."""
        return step.finished_at is not None or step.execution_id in self._left

    def _callers(self, step: FlowStep) -> set[str]:
        """The executions `step` was called in, up to the first one of this process."""
        found: set[str] = set()
        caller = self._steps.get(step.causation_id or "")
        while caller is not None and caller.execution_id not in found:
            found.add(caller.execution_id)
            caller = self._steps.get(caller.causation_id or "")
        return found

    def _was_handled(self, step: FlowStep) -> bool:
        """Whether `step` and every caller of it are over and nobody announced its end in time:
        its error was answered by an error handler of the bus."""
        over = [self._left.get(one) for one in (step.execution_id, *self._callers(step))]
        return all(
            one is not None and time.monotonic() - one > ANNOUNCED_WITHIN for one in over
        )

    def _finished(self, step: FlowStep) -> None:
        """The step ended: whoever waits for one looks again. With it end those that are over and
        nobody announces: the callers its failure went through, and what failed inside it when it
        answered all the same."""
        with self._ended:
            now = datetime.now(UTC)
            step.finished_at = now
            failed = step.outcome is StepOutcome.FAILED
            callers = self._callers(step) if failed else set()
            ended = [step]
            for one in self._flows.get(step.correlation_id, []):
                if one.finished_at is not None or one.execution_id not in self._left:
                    continue
                if one.execution_id in callers or step.execution_id in self._callers(one):
                    one.finished_at = now
                    ended.append(one)
            self._ended.notify_all()
        for one in ended:
            self._tell(one)

    def _completed(self, event: Any) -> None:
        """A use case answered."""
        step = self._steps.get(event.execution_id)
        if step is None:
            return
        step.outcome = StepOutcome.COMPLETED
        step.response = event.response
        step.context = dict(event.context)
        self._finished(step)

    def _failed(self, event: Any) -> None:
        """A failure was announced from a use case."""
        step = self._steps.get(event.execution_id)
        if step is None:
            return
        step.outcome = StepOutcome.FAILED
        step.context = dict(event.context) or step.context
        step.failure_kind = event.kind
        step.failure = f"{event.error_type}: {event.error}"
        self._finished(step)

    def _logged(
        self, logger: Any, level: str, line: MutableMapping[str, Any]
    ) -> MutableMapping[str, Any]:
        """structlog's processor: the line on the step running in its thread, its fields as JSON
        values, passed on as it came. A logger bound while flows were recorded still has this
        processor after `stop`, and it records nothing then."""
        step = self.step(_running_execution_id()) if self._recording else None
        if step is not None:
            fields = json_values({key: one for key, one in line.items() if key != "event"})
            step.logs.append(
                FlowLog(level=level, event=str(line.get("event", "")), fields=fields)
            )
        return line

    def _statement_started(self, connection: Any, *arguments: Any) -> None:
        """SQLAlchemy's `before_cursor_execute`: when the statement started."""
        connection.info.setdefault(STATEMENTS_STARTED, []).append(time.perf_counter())

    def _statement_ran(
        self, connection: Any, cursor: Any, statement: str, *arguments: Any
    ) -> None:
        """SQLAlchemy's `after_cursor_execute`: the statement on the step running in its
        thread — its text, the rows the driver counted, how long it took."""
        started = connection.info.get(STATEMENTS_STARTED) or [time.perf_counter()]
        took = (time.perf_counter() - started.pop()) * 1000
        step = self.step(_running_execution_id()) if self._recording else None
        if step is not None:
            step.statements.append(
                FlowStatement(
                    sql=statement, rows=cursor.rowcount, milliseconds=round(took, 2)
                )
            )

    def _statement_failed(self, failed: Any) -> None:
        """SQLAlchemy's `handle_error`: a statement the driver refused, on the step running in
        its thread, with the driver's error. An error that is no statement's — a connection that
        did not open, a commit — is not one."""
        if failed.statement is None:
            return
        connection = failed.connection
        started = (
            connection.info.get(STATEMENTS_STARTED)
            if connection is not None and not connection.closed and not connection.invalidated
            else None
        )
        took = (time.perf_counter() - started.pop()) * 1000 if started else 0.0
        step = self.step(_running_execution_id()) if self._recording else None
        if step is not None:
            error = failed.original_exception
            step.statements.append(
                FlowStatement(
                    sql=failed.statement,
                    rows=-1,
                    milliseconds=round(took, 2),
                    failure=f"{type(error).__name__}: {error}",
                )
            )

    def ignore(self, bus: str) -> None:
        """Record none of the use cases of the bus named `bus`."""
        self._ignored.add(bus)

    def watch(self, engine: Any) -> None:
        """Record the SQL each step runs on `engine` — a SQLAlchemy `Engine`, the one a
        `Database` stands on. Watching one twice records it once."""
        from sqlalchemy import event

        if any(engine is watched for watched in self._watched):
            return
        self._watched.append(engine)
        event.listen(engine, "before_cursor_execute", self._statement_started)
        event.listen(engine, "after_cursor_execute", self._statement_ran)
        event.listen(engine, "handle_error", self._statement_failed)

    def start(self) -> None:
        """Record from now on — every bus of the process. Starting twice records once."""
        with self._lock:
            if self._recording:
                return
            self._recording = True
        start_listeners.subscribe(self._started)
        completion_listeners.subscribe(self._completed)
        failure_listeners.subscribe(self._failed)
        self._before = metrics.recorder
        metrics.use(_Attributing(self, self._before))
        self._processors = list(structlog.get_config()["processors"])
        structlog.configure(processors=[self._logged, *self._processors])

    def stop(self) -> None:
        """Record nothing more; what was recorded stays readable."""
        with self._lock:
            if not self._recording:
                return
            self._recording = False
        start_listeners.unsubscribe(self._started)
        completion_listeners.unsubscribe(self._completed)
        failure_listeners.unsubscribe(self._failed)
        metrics.use(self._before)
        processors = structlog.get_config()["processors"]
        structlog.configure(processors=[one for one in processors if one != self._logged])

    @contextmanager
    def recording(self) -> Generator["FlowRecorder"]:
        """Record for the block."""
        self.start()
        try:
            yield self
        finally:
            self.stop()

    def clear(self) -> None:
        """Forget every flow recorded."""
        with self._lock:
            self._flows.clear()
            self._steps.clear()
            self._left.clear()

    def flow(self, correlation_id: str | None = None) -> FlowRecord:
        """One correlation's flow — empty when it was not recorded — or, with none named,
        every step recorded, in the order it started."""
        with self._lock:
            if correlation_id is not None:
                return FlowRecord(list(self._flows.get(correlation_id, [])))
            steps = [step for flow in self._flows.values() for step in flow]
        return FlowRecord(sorted(steps, key=lambda step: step.started_at))

    def wait_for(
        self, use_case: str, correlation_id: str, timeout: timedelta = timedelta(seconds=5)
    ) -> FlowStep:
        """The first step of `use_case` — in full or its last segment — under `correlation_id`
        that ended — completed, failed or interrupted —, the moment it does; `StepNotReached`, a `TimeoutError`
        that names what ran, after `timeout`.

            recorder.wait_for("CommandConfirmPayment", "c-41")   ->  FlowStep(outcome=COMPLETED, …)
            recorder.wait_for("CommandRefund", "c-41")
                ->  StepNotReached: no CommandRefund ended under c-41 within 5.0 s; under it ran:
                    payments.CommandConfirmPayment (completed)
        """
        deadline = time.monotonic() + timeout.total_seconds()
        with self._ended:
            while True:
                steps = self._flows.get(correlation_id, [])
                for step in FlowRecord(steps).of(use_case):
                    if step.finished_at is None and self._was_handled(step):
                        step.finished_at = datetime.now(UTC)
                    if step.finished_at is not None:
                        return step
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    ran = ", ".join(f"{one.use_case} ({one.outcome})" for one in steps)
                    raise exceptions.StepNotReached(
                        f"no {use_case} ended under {correlation_id} within "
                        f"{timeout.total_seconds()} s; under it ran: {ran or 'nothing'}"
                    )
                self._ended.wait(min(remaining, ANNOUNCED_WITHIN))
