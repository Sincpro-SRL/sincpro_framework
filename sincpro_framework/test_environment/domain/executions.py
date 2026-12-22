"""What ran in a test run: each use case with who ran it, its SQL, its logs and the calls it made on
its dependencies."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import Field

from sincpro_framework.sincpro_abstractions import DataTransferObject


class ExecutionStatus(StrEnum):
    """How a use case ended."""

    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    INTERRUPTED = "interrupted"
    """A use case it called failed, and the error went through it."""


class ExecutionContext(DataTransferObject):
    """What the context held when the use case ran."""

    user_id: str | None = None
    tenant_id: str | None = None
    language: str | None = None
    timezone: str | None = None
    values: dict[str, Any] = Field(default_factory=dict)
    """Everything it held, by key — the four above included."""


class ExecutionError(DataTransferObject):
    """What a use case raised."""

    type: str
    message: str
    kind: str
    """The framework's kind of failure: `not_found`, `permission_denied`, `domain`…"""


class SqlStatement(DataTransferObject):
    """One statement a use case ran, without its values."""

    sql: str
    row_count: int
    duration_milliseconds: float
    error: str = ""


class LogEntry(DataTransferObject):
    """One line a use case logged."""

    level: str
    message: str
    fields: dict[str, Any] = Field(default_factory=dict)


DATASET_VALUE = "sincpro_test_dataset"
"""The value of the context that names the dataset an execution creates."""


class DependencyCall(DataTransferObject):
    """One call a use case made on one of its dependencies."""

    bounded_context: str
    dependency: str
    method: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    """By name; those given by position under `args`."""
    response: Any = None
    error: str = ""
    was_monkey_patched: bool = False


class Execution(DataTransferObject):
    """One execution of a use case."""

    execution_id: str
    caused_by_execution_id: str | None = None
    correlation_id: str
    bounded_context: str
    use_case: str
    """The class of its Command."""
    dataset: str = ""
    """The dataset that was being created: this is what the test starts from, not what it did."""
    status: ExecutionStatus
    command: Any = None
    response: Any = None
    context: ExecutionContext
    error: ExecutionError | None = None
    sql_statements: list[SqlStatement] = Field(default_factory=list)
    log_entries: list[LogEntry] = Field(default_factory=list)
    dependency_calls: list[DependencyCall] = Field(default_factory=list)
    cache_operations: list[str] = Field(default_factory=list)
    """`namespace: hit`, `namespace: computed`…"""
    idempotency_operations: list[str] = Field(default_factory=list)
    started_at: datetime
    finished_at: datetime | None = None
