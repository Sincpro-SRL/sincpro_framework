"""An execution while it is recorded: what `ExecutionRecorder` writes as the use case runs, in this
process. A test reads it as an `Execution`, once `ExecutionRecording` kept it.

Context: an `Execution` travels between processes and never changes; this one is written by the
use case's own thread, a call and a statement at a time.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sincpro_framework.test_environment.domain.executions import (
    ExecutionStatus,
    LogEntry,
    SqlStatement,
)


@dataclass
class RecordedCall:
    """One call an execution made on a dependency of its bounded context."""

    dependency: str
    method: str
    """The method called — `call` when the dependency is itself a function."""
    arguments: dict[str, Any] = field(default_factory=dict)
    """What it was called with, as JSON values: `args` by position, the rest by name."""
    answer: Any = None
    """What the dependency answered, as JSON values — `None` too while it has not."""
    failure: str = ""
    """The type and message of the error it raised — empty when it answered."""
    was_monkey_patched: bool = False


@dataclass
class RecordedExecution:
    """One execution of a use case."""

    use_case: str
    """`payments.CommandPayMonthlyDues`."""
    bounded_context: str
    execution_id: str
    causation_id: str | None
    """The execution that called this one — `None` for the first of its correlation."""
    correlation_id: str
    command: dict[str, Any]
    context: dict[str, Any]
    """What the context held: when it ended — who acted, as access resolved them —, or when it
    started while it runs."""
    started_at: datetime
    status: ExecutionStatus = ExecutionStatus.INTERRUPTED
    """How it ended. `INTERRUPTED` until it is announced: a use case it called failed and the
    failure went through it, or it is still running."""
    finished_at: datetime | None = None
    response: Any = None
    failure_kind: str = ""
    """The `FailureKind` a failure is answered with on every wire."""
    failure: str = ""
    """The failure's type and message."""
    cache: list[tuple[str, str]] = field(default_factory=list)
    """What every cache call did while it ran: `(namespace, outcome)` — `hit`, `computed`…"""
    idempotency: list[tuple[str, str]] = field(default_factory=list)
    """What every idempotent run did: `(namespace, outcome)` — `claimed`, `replayed`…"""
    sql_statements: list[SqlStatement] = field(default_factory=list)
    """Its own, not those of the use cases it called — as its logs and its calls."""
    log_entries: list[LogEntry] = field(default_factory=list)
    calls: list[RecordedCall] = field(default_factory=list)
