"""A flow as it ran: each use case of it, in order, and what every component did inside it.

    flow.use_cases          ["payments.CommandPayMonthlyDues", "colegiados.CommandUpdateCoverage"]
    flow.denied             the steps access refused — permission or authentication
    flow.failed             every step that did not answer
    flow.steps[0].cache     [("rates", "hit")]
    flow.as_json()          the whole flow as JSON values — for a UI test, an AI agent, a file
    flow.for_snapshot()     the same, with what changes on every run masked — for regression

Context: a flow is what one request or one test set going — one `correlation_id`, or every
correlation a test started. A step is one execution of a use case: its context, its Command,
its answer or its failure, and what the cache and the idempotency did while it ran.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any


class StepOutcome(StrEnum):
    """How one use case of a flow ended."""

    COMPLETED = "completed"
    """It answered."""
    FAILED = "failed"
    """It raised, and the failure was announced from it."""
    INTERRUPTED = "interrupted"
    """It did not answer: a use case it called failed and the failure went through it, or it is
    still running."""


ACCESS_REFUSALS = frozenset({"permission_denied", "unauthenticated"})
"""The failure kinds that mean access refused the step."""


@dataclass
class FlowStep:
    """One execution of a use case inside a flow."""

    use_case: str
    """`payments.CommandPayMonthlyDues`."""
    bus: str
    level: str
    """`feature` or `application_service`."""
    execution_id: str
    causation_id: str | None
    """The execution that called this one — `None` for the first of a flow."""
    correlation_id: str
    command: dict[str, Any]
    """The DTO it was handed, as JSON values."""
    context: dict[str, Any]
    """What the flow carried when it started: user, tenant, language and whatever the project
    put in its context."""
    started_at: datetime
    outcome: StepOutcome = StepOutcome.INTERRUPTED
    finished_at: datetime | None = None
    response: Any = None
    """What it answered, as JSON values."""
    failure_kind: str = ""
    """The `FailureKind` a failure is answered with on every wire — `permission_denied`,
    `not_found`, `domain`…"""
    failure: str = ""
    """The failure's type and message."""
    cache: list[tuple[str, str]] = field(default_factory=list)
    """What every cache call did while it ran: `(namespace, outcome)` — `hit`, `computed`,
    `stale`…"""
    idempotency: list[tuple[str, str]] = field(default_factory=list)
    """What every idempotent run did: `(namespace, outcome)` — `claimed`, `replayed`…"""
    measured: list[tuple[str, dict[str, str], float]] = field(default_factory=list)
    """Every other measurement taken while it ran: `(instrument, labels, value)`."""

    @property
    def denied(self) -> bool:
        """Whether access refused it."""
        return self.failure_kind in ACCESS_REFUSALS

    @property
    def milliseconds(self) -> float | None:
        """How long it ran — `None` while it has not ended."""
        if self.finished_at is None:
            return None
        return (self.finished_at - self.started_at).total_seconds() * 1000

    def as_json(self) -> dict[str, Any]:
        """The step as JSON values."""
        return {
            "use_case": self.use_case,
            "bus": self.bus,
            "level": self.level,
            "execution_id": self.execution_id,
            "causation_id": self.causation_id,
            "correlation_id": self.correlation_id,
            "outcome": str(self.outcome),
            "command": self.command,
            "response": self.response,
            "failure_kind": self.failure_kind,
            "failure": self.failure,
            "denied": self.denied,
            "context": self.context,
            "cache": [list(one) for one in self.cache],
            "idempotency": [list(one) for one in self.idempotency],
            "measured": [
                {"instrument": name, "labels": labels, "value": value}
                for name, labels, value in self.measured
            ],
            "started_at": self.started_at.isoformat(),
            "milliseconds": self.milliseconds,
        }


_IDENTIFIER = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$|^[0-9a-f]{32}$"
)
_MOMENT = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?([+-]\d{2}:?\d{2}|Z)?$"
)
_CHANGES_EVERY_RUN = frozenset(
    {"execution_id", "causation_id", "correlation_id", "started_at", "milliseconds"}
)


def masked(value: Any) -> Any:
    """`value` with what changes on every run replaced: an identifier by `<id>`, a moment by
    `<moment>` — inside lists and objects too.

        masked({"id": "0192a1c4-…", "at": "2026-12-21T10:00:00", "name": "Ana"})
            ->  {"id": "<id>", "at": "<moment>", "name": "Ana"}
    """
    if isinstance(value, dict):
        return {key: masked(one) for key, one in value.items()}
    if isinstance(value, list | tuple):
        return [masked(one) for one in value]
    if isinstance(value, str) and _IDENTIFIER.match(value):
        return "<id>"
    if isinstance(value, str) and _MOMENT.match(value):
        return "<moment>"
    return value


@dataclass
class FlowRecord:
    """The steps of a flow, in the order they started."""

    steps: list[FlowStep] = field(default_factory=list)

    @property
    def use_cases(self) -> list[str]:
        """The use cases that ran, in order."""
        return [step.use_case for step in self.steps]

    @property
    def denied(self) -> list[FlowStep]:
        """The steps access refused."""
        return [step for step in self.steps if step.denied]

    @property
    def failed(self) -> list[FlowStep]:
        """The steps that did not answer — failed, or interrupted by a failure inside."""
        return [step for step in self.steps if step.outcome is not StepOutcome.COMPLETED]

    @property
    def correlation_ids(self) -> list[str]:
        """Each correlation of the flow, in the order it started."""
        return list(dict.fromkeys(step.correlation_id for step in self.steps))

    def of(self, use_case: type | str) -> list[FlowStep]:
        """The steps of one use case — its Command or its name, in full or the last segment."""
        name = use_case if isinstance(use_case, str) else use_case.__name__
        return [
            step
            for step in self.steps
            if name in (step.use_case, step.use_case.rsplit(".", 1)[-1])
        ]

    def as_json(self) -> dict[str, Any]:
        """The flow as JSON values: its correlations and its steps."""
        return {
            "correlation_ids": self.correlation_ids,
            "steps": [step.as_json() for step in self.steps],
        }

    def for_snapshot(self) -> list[dict[str, Any]]:
        """The steps with what changes on every run left out or masked — ids, moments,
        durations — and each step's caller named by its position, so the same behaviour gives
        the same value on every run and a regression shows as a difference.

            [{"use_case": "payments.CommandPayMonthlyDues", "called_by": None,
              "outcome": "completed", "cache": [["rates", "computed"]], …},
             {"use_case": "colegiados.CommandUpdateCoverage", "called_by": 0, …}]
        """
        position = {step.execution_id: index for index, step in enumerate(self.steps)}
        written = []
        for step in self.steps:
            one = {
                key: value
                for key, value in step.as_json().items()
                if key not in _CHANGES_EVERY_RUN
            }
            one["called_by"] = position.get(step.causation_id or "")
            written.append(masked(one))
        return written
