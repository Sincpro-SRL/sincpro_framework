"""`ExecutionRecorder`: every use case of every bus of the process, recorded as it runs, with what
the cache and the idempotency did inside it, the SQL it ran and what it logged.

    recorder = ExecutionRecorder(keep=20, records=is_open, changed=save)
    recorder.start()
    recorder.watch(database.engine)       the SQL each execution runs there, on it
    recorder.ignore(billing)                  a bus that is no part of the application: none of its own

Context: built on what every bus already announces, with no instrumentation of its own and no
OpenTelemetry: the process's start, completion and failure listeners — every use case of every
bus — and the process's metrics recorder, through which the cache's and the idempotency's
outcomes already go. Each measurement is given to the use case running in its thread, read from
the execution context. The recorder that was in place before keeps receiving every
measurement: a service whose executions are recorded still exports its metrics. The logs the same
way: a processor at the head of structlog's chain hands each line to the execution running, and
passes it on as it came. A line the logger's level filters is never seen. The SQL from SQLAlchemy's
own cursor events on the engines it is told to watch; SQLAlchemy is an extra, so it is imported
only by `watch`.
"""

import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, MutableMapping
from datetime import UTC, datetime
from typing import Any

import structlog

from sincpro_framework.bus_pipeline.incomes.listeners import start_listeners
from sincpro_framework.bus_pipeline.outcomes.listeners import (
    completion_listeners,
    failure_listeners,
)
from sincpro_framework.context import use_context
from sincpro_framework.observability.metrics import Instrument, Recorder, metrics
from sincpro_framework.test_environment.domain.executions import (
    ExecutionStatus,
    LogEntry,
    SqlStatement,
)
from sincpro_framework.test_environment.domain.json_values import json_values
from sincpro_framework.test_environment.domain.recorded_executions import (
    RecordedCall,
    RecordedExecution,
)

CACHE_OUTCOMES = "sincpro.cache.outcomes"
IDEMPOTENCY_OUTCOMES = "sincpro.idempotency.outcomes"
USE_CASE_DURATION = "sincpro.use_case.duration"
"""Measured when a use case ends, however it does: that the execution is over, not a measurement of
its own."""
STATEMENTS_STARTED = "sincpro_test_environment_statements_started"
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
    """The process's metrics recorder while executions are recorded: each measurement to the
    execution running in its thread, and to the recorder that was there before."""

    def __init__(self, recorder: "ExecutionRecorder", before: Recorder | None) -> None:
        self.recorder = recorder
        self.before = before

    def _attributed(
        self, instrument: Instrument, value: float, labels: Mapping[str, str]
    ) -> None:
        """What a cache or an idempotent run did, on the execution running now; nothing outside a
        use case."""
        recorded = self.recorder.find(_running_execution_id())
        if recorded is None:
            return
        if instrument.name == USE_CASE_DURATION:
            self.recorder.end(recorded)
            return
        namespace = labels.get("sincpro.namespace", "-")
        outcome = labels.get("sincpro.outcome", "")
        if instrument.name == CACHE_OUTCOMES:
            recorded.cache.append((namespace, outcome))
        elif instrument.name == IDEMPOTENCY_OUTCOMES:
            recorded.idempotency.append((namespace, outcome))

    def add(self, instrument: Instrument, value: float, labels: Mapping[str, str]) -> None:
        self._attributed(instrument, value, labels)
        if self.before is not None:
            self.before.add(instrument, value, labels)

    def record(self, instrument: Instrument, value: float, labels: Mapping[str, str]) -> None:
        self._attributed(instrument, value, labels)
        if self.before is not None:
            self.before.record(instrument, value, labels)


class ExecutionRecorder:
    """The executions of the process, kept by correlation — the last `keep` of them."""

    def __init__(
        self,
        keep: int,
        records: Callable[[str], bool],
        changed: Callable[[RecordedExecution], None],
    ) -> None:
        """Nothing recorded yet. `keep` bounds what a long-running service holds: the oldest
        correlation is forgotten when a newer one would make more. `records` says which
        correlations are recorded, and `changed` is told of each execution when it starts, when it
        is over and when its end is announced."""
        self.keep = keep
        self.records = records
        self.changed = changed
        self._lock = threading.Lock()
        self._ignored: set[str] = set()
        self._by_correlation: OrderedDict[str, list[RecordedExecution]] = OrderedDict()
        self._recorded: dict[str, RecordedExecution] = {}
        self._over: set[str] = set()
        self._before: Recorder | None = None
        self._processors: list[Any] = []
        self._watched: list[Any] = []
        self._recording = False

    def find(self, execution_id: str) -> RecordedExecution | None:
        """What was recorded of an execution — `None` when it was not recorded."""
        return self._recorded.get(execution_id)

    def is_recording_this_execution(self) -> bool:
        """Whether a call made now, in this thread, would be written on it."""
        return self._recording and self.find(_running_execution_id()) is not None

    def called(
        self, dependency: str, method: str, arguments: dict[str, Any]
    ) -> RecordedCall | None:
        """A call on a dependency, on the execution running in this thread — answered, so
        what it answers or raises is written on it; `None` outside a use case, or while the
        recorder is stopped."""
        recorded = self.find(_running_execution_id()) if self._recording else None
        if recorded is None:
            return None
        call = RecordedCall(dependency, method, arguments)
        recorded.calls.append(call)
        return call

    def _started(self, event: Any) -> None:
        """A use case began: recorded under its correlation — the caller read from the
        execution context, which the event does not carry."""
        if event.bus in self._ignored:
            return
        if not self.records(event.correlation_id or event.execution_id):
            return
        try:
            execution = use_context().execution
        except Exception:
            execution = None
        caller = execution.causation_id if execution is not None else None
        recorded = RecordedExecution(
            use_case=event.use_case,
            bounded_context=event.bus,
            execution_id=event.execution_id,
            causation_id=caller,
            correlation_id=event.correlation_id or event.execution_id,
            command=event.dto,
            context=dict(event.context),
            started_at=datetime.now(UTC),
        )
        with self._lock:
            executions = self._by_correlation.setdefault(recorded.correlation_id, [])
            self._by_correlation.move_to_end(recorded.correlation_id)
            executions.append(recorded)
            self._recorded[recorded.execution_id] = recorded
            while len(self._by_correlation) > self.keep:
                _, forgotten = self._by_correlation.popitem(last=False)
                for one in forgotten:
                    self._recorded.pop(one.execution_id, None)
                    self._over.discard(one.execution_id)
        self.changed(recorded)

    def end(self, recorded: RecordedExecution) -> None:
        """The use case of `recorded` is over. How it ended is announced after: its answer by itself,
        a failure once, by the execution it started in. Its context is read here, for a caller the
        failure went through is announced by nobody, and who runs it is known after it starts.
        """
        recorded.context = {**recorded.context, **use_context().flow()}
        self._over.add(recorded.execution_id)
        self.changed(recorded)

    def is_over(self, recorded: RecordedExecution) -> bool:
        """Whether the use case of `recorded` is over, its end announced or not."""
        return recorded.finished_at is not None or recorded.execution_id in self._over

    def _callers(self, recorded: RecordedExecution) -> set[str]:
        """The executions `recorded` was called in, up to the first one of this process."""
        found: set[str] = set()
        caller = self._recorded.get(recorded.causation_id or "")
        while caller is not None and caller.execution_id not in found:
            found.add(caller.execution_id)
            caller = self._recorded.get(caller.causation_id or "")
        return found

    def _finished(self, recorded: RecordedExecution) -> None:
        """It ended. With it end those that are over and nobody announces: the callers its failure went through, and what failed inside it when it
        answered all the same."""
        with self._lock:
            now = datetime.now(UTC)
            recorded.finished_at = now
            failed = recorded.status is ExecutionStatus.FAILED
            callers = self._callers(recorded) if failed else set()
            ended = [recorded]
            for one in self._by_correlation.get(recorded.correlation_id, []):
                if one.finished_at is not None or one.execution_id not in self._over:
                    continue
                if one.execution_id in callers or recorded.execution_id in self._callers(one):
                    one.finished_at = now
                    ended.append(one)
        for one in ended:
            self.changed(one)

    def _completed(self, event: Any) -> None:
        """A use case answered."""
        recorded = self._recorded.get(event.execution_id)
        if recorded is None:
            return
        recorded.status = ExecutionStatus.COMPLETED
        recorded.response = event.response
        recorded.context = dict(event.context)
        self._finished(recorded)

    def _failed(self, event: Any) -> None:
        """A failure was announced from a use case."""
        recorded = self._recorded.get(event.execution_id)
        if recorded is None:
            return
        recorded.status = ExecutionStatus.FAILED
        recorded.context = dict(event.context) or recorded.context
        recorded.failure_kind = event.kind
        recorded.failure = f"{event.error_type}: {event.error}"
        self._finished(recorded)

    def _logged(
        self, logger: Any, level: str, line: MutableMapping[str, Any]
    ) -> MutableMapping[str, Any]:
        """structlog's processor: the line on the execution running in its thread, its fields as JSON
        values, passed on as it came. A logger bound while they were recorded still has this
        processor after `stop`, and it records nothing then."""
        recorded = self.find(_running_execution_id()) if self._recording else None
        if recorded is not None:
            fields = json_values({key: one for key, one in line.items() if key != "event"})
            recorded.log_entries.append(
                LogEntry(level=level, message=str(line.get("event", "")), fields=fields)
            )
        return line

    def _statement_started(self, connection: Any, *arguments: Any) -> None:
        """SQLAlchemy's `before_cursor_execute`: when the statement started."""
        connection.info.setdefault(STATEMENTS_STARTED, []).append(time.perf_counter())

    def _statement_ran(
        self, connection: Any, cursor: Any, statement: str, *arguments: Any
    ) -> None:
        """SQLAlchemy's `after_cursor_execute`: the statement on the execution running in its
        thread — its text, the rows the driver counted, how long it took."""
        started = connection.info.get(STATEMENTS_STARTED) or [time.perf_counter()]
        took = (time.perf_counter() - started.pop()) * 1000
        recorded = self.find(_running_execution_id()) if self._recording else None
        if recorded is not None:
            recorded.sql_statements.append(
                SqlStatement(
                    sql=statement,
                    row_count=cursor.rowcount,
                    duration_milliseconds=round(took, 2),
                )
            )

    def _statement_failed(self, failed: Any) -> None:
        """SQLAlchemy's `handle_error`: a statement the driver refused, on the execution running in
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
        recorded = self.find(_running_execution_id()) if self._recording else None
        if recorded is not None:
            error = failed.original_exception
            recorded.sql_statements.append(
                SqlStatement(
                    sql=failed.statement,
                    row_count=-1,
                    duration_milliseconds=round(took, 2),
                    error=f"{type(error).__name__}: {error}",
                )
            )

    def ignore(self, bounded_context: str) -> None:
        """Record none of the use cases of `bounded_context`."""
        self._ignored.add(bounded_context)

    def watch(self, engine: Any) -> None:
        """Record the SQL each execution runs on `engine` — a SQLAlchemy `Engine`, the one a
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
