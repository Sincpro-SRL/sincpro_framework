"""`ExecutionRecording`: each use case of a test run kept as it runs, for every process to read.

Context: the framework announces when a use case starts and ends; `FlowRecorder` already listens and
gathers its SQL, its logs and its calls. What this adds is which executions are kept — those of an
open test run and no other — and where: in the storage of the environment, not in the memory of the
process, so a use case that ran in a worker or in another replica is read like any other.
"""

import inspect
from typing import Any

from sincpro_framework.context import use_context
from sincpro_framework.sincpro_logger import logger
from sincpro_framework.test_environment.adapters.introspection import DependencyIntrospection
from sincpro_framework.test_environment.domain.executions import (
    DATASET_VALUE,
    DependencyCall,
    Execution,
    ExecutionContext,
    ExecutionError,
    ExecutionStatus,
    LogEntry,
    SqlStatement,
)
from sincpro_framework.test_environment.infrastructure.test_run_storage import TestRunStorage
from sincpro_framework.test_environment.services.application_clock import ApplicationClock
from sincpro_framework.testing.domain.flows import FlowCall, FlowStep, StepOutcome
from sincpro_framework.testing.domain.json_values import json_values
from sincpro_framework.testing.services.recording import FlowRecorder

TEST_RUNS_KEPT = 20
"""How many test runs this process remembers beside the storage: what ties an execution to the
one that called it while they run."""


def _text(value: Any) -> str | None:
    return None if value is None else str(value)


def _error_of(step: FlowStep) -> ExecutionError | None:
    if not step.failure:
        return None
    error_type, _, message = step.failure.partition(": ")
    return ExecutionError(type=error_type, message=message, kind=str(step.failure_kind))


class ExecutionRecording:
    """What records the executions of one environment, in one process."""

    def __init__(
        self,
        storage: TestRunStorage,
        introspection: DependencyIntrospection,
        clock: ApplicationClock,
    ) -> None:
        self.storage = storage
        self.clock = clock
        self.introspection = introspection
        self._not_kept: dict[str, str] = {}
        """What could not be kept of each test run, until its storage answers again."""
        self.recorder = FlowRecorder(
            keep=TEST_RUNS_KEPT, records=self._is_recorded, changed=self._save
        )

    def current_test_run(self) -> str:
        """The test run this thread works for — empty when it works for none."""
        context = use_context()
        execution = context.execution
        correlation_id = (
            execution.correlation_id
            if execution is not None
            else context.get("correlation_id")
        )
        found = str(correlation_id or "")
        return found if found and self.storage.is_open(found) else ""

    def _is_recorded(self, correlation_id: str) -> bool:
        """Asked as each use case begins, which is when this process learns what time it is."""
        self.clock.follow()
        return self.storage.is_open(correlation_id) and self.storage.has_room(correlation_id)

    def _call(self, step: FlowStep, call: FlowCall) -> DependencyCall:
        """The call with its arguments by name, those given by position included."""
        described = self.introspection.dependencies[call.dependency]
        given = {name: one for name, one in call.arguments.items() if name != "args"}
        method = described.methods.get(call.method)
        by_position = call.arguments.get("args", [])
        named = [
            name
            for name, one in (method.parameters if method else {}).items()
            if one.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
        ]
        if len(by_position) <= len(named):
            arguments = {**dict(zip(named, by_position, strict=False)), **given}
        else:
            arguments = call.arguments
        return DependencyCall(
            bounded_context=step.bus,
            dependency=call.dependency,
            method=call.method,
            arguments=arguments,
            response=call.answer,
            error=call.failure,
            was_monkey_patched=call.simulated,
        )

    def _execution(self, step: FlowStep) -> Execution:
        """`step` as a test reads it. One that is over and whose end nobody announced is
        interrupted: the announcement, when there is one, comes right after and corrects it.
        """
        if step.outcome is StepOutcome.INTERRUPTED and not self.recorder.is_over(step):
            status = ExecutionStatus.RUNNING
        else:
            status = ExecutionStatus(step.outcome.value)
        values = json_values(step.context)
        dataset = _text(values.pop(DATASET_VALUE, None)) or ""
        return Execution(
            execution_id=step.execution_id,
            caused_by_execution_id=step.causation_id,
            correlation_id=step.correlation_id,
            bounded_context=step.bus,
            use_case=step.use_case.removeprefix(f"{step.bus}."),
            dataset=dataset,
            status=status,
            command=json_values(step.command),
            response=json_values(step.response),
            context=ExecutionContext(
                user_id=_text(values.get("user_id")),
                tenant_id=_text(values.get("tenant_id")),
                language=_text(values.get("lang")),
                timezone=_text(values.get("timezone")),
                values=values,
            ),
            error=_error_of(step),
            sql_statements=[
                SqlStatement(
                    sql=one.sql,
                    row_count=one.rows,
                    duration_milliseconds=one.milliseconds,
                    error=one.failure,
                )
                for one in step.statements
            ],
            log_entries=[
                LogEntry(level=one.level, message=one.event, fields=one.fields)
                for one in step.logs
            ],
            dependency_calls=[self._call(step, one) for one in step.calls],
            cache_operations=[f"{name}: {outcome}" for name, outcome in step.cache],
            idempotency_operations=[
                f"{name}: {outcome}" for name, outcome in step.idempotency
            ],
            started_at=step.started_at,
            finished_at=step.finished_at,
        )

    def tell_what_was_not_kept(self, test_run_id: str) -> None:
        """A problem of the run: a test that counts executions must not pass on lost evidence."""
        problem = self._not_kept.get(test_run_id)
        if problem is not None:
            self.storage.add_problem(test_run_id, problem)
            self._not_kept.pop(test_run_id, None)

    def _save(self, step: FlowStep) -> None:
        """Keep `step` as it stands. What goes wrong here is logged and never reaches the use
        case, which is the one under test."""
        try:
            if not self.storage.is_open(step.correlation_id):
                return  # what a finished test left running
            self.storage.save_execution(step.correlation_id, self._execution(step))
            self.tell_what_was_not_kept(step.correlation_id)
        except Exception as error:
            problem = f"the execution of {step.use_case} was not kept: {error!r}"
            logger.warning(problem)
            self._not_kept[step.correlation_id] = problem
            while len(self._not_kept) > TEST_RUNS_KEPT:
                self._not_kept.pop(next(iter(self._not_kept)))
