"""A flow as it ran: each use case of it, in order, and what every component did inside it.

    flow.use_cases          ["payments.CommandPayMonthlyDues", "colegiados.CommandUpdateCoverage"]
    flow.denied             the steps access refused — permission or authentication
    flow.failed             every step that did not answer
    flow.outline            ["shop.CommandPayOrder", "  billing.CommandIssueInvoice"]: who called whom
    flow.writes             ["billing.CommandIssueInvoice"]: those that wrote
    flow.only(CommandPay)   its one step: .actor, .command, .response, .calls, .statements
    print(flow)             the whole flow as a tree, to see what there is to assert
    flow.steps[0].cache     [("rates", "hit")]
    flow.as_json()          the whole flow as JSON values — for a UI test, an AI agent, a file
    flow.for_snapshot()     the same, with what changes on every run masked — for regression

Context: a flow is what one request or one test set going — one `correlation_id`, or every
correlation a test started. A step is one execution of a use case: its context, its Command,
its answer or its failure, and what the cache and the idempotency did while it ran.
"""

import json
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from sincpro_framework.testing.domain.masking import masked
from sincpro_framework.testing.domain.writing_statements import writing_statement

WRITING = writing_statement()
_UNITS_OF_TIME = frozenset({"ns", "us", "ms", "s", "min", "h"})
_CHANGES_EVERY_RUN = frozenset(
    {"execution_id", "causation_id", "correlation_id", "started_at", "milliseconds", "logs"}
)
"""Left out of a snapshot. The logs with them: a line carries its moment and the line number it
was logged from, which an unrelated edit moves."""


class StepOutcome(StrEnum):
    """How one use case of a flow ended."""

    COMPLETED = "completed"
    """It answered."""
    FAILED = "failed"
    """It raised, and the failure was announced from it — as when a call to another service
    failed: each service announces its own."""
    INTERRUPTED = "interrupted"
    """It did not answer: a use case it called failed and the failure went through it, in
    the same process, or it is still running."""


ACCESS_REFUSALS = frozenset({"permission_denied", "unauthenticated"})
"""The failure kinds that mean access refused the step."""


@dataclass
class FlowStatement:
    """One SQL statement a step ran on a watched database — never its values, which SQLAlchemy
    binds apart from the statement."""

    sql: str
    rows: int
    """The rows it returned or changed, as the driver counts them — `-1` when it does not."""
    milliseconds: float
    failure: str = ""
    """The driver's error, when it refused the statement — `OperationalError: no such table: …`,
    in the driver's own words, which may quote a value."""


@dataclass
class FlowLog:
    """One line a step logged — the project's, the framework's (a circuit opening, a retry),
    a library's that logs through structlog."""

    level: str
    event: str
    fields: dict[str, Any] = field(default_factory=dict)
    """Everything else the line carried: the logger's name, the bound values, where it was
    logged."""


@dataclass
class FlowCall:
    """One call a step made on a dependency its service exposes as watched
    (`TestExposure.watch`) — which dependency, which method, with what."""

    dependency: str
    method: str
    """The method called — `call` when the dependency is itself a function."""
    arguments: dict[str, Any] = field(default_factory=dict)
    """What it was called with, as JSON values: `args` by position, the rest by name."""
    answer: Any = field(default=None, compare=False)
    """What the dependency answered, as JSON values — `None` too while it has not. Two calls are
    equal by what was called, so a test compares `FlowCall("notifier", "welcome", {…})`."""
    failure: str = field(default="", compare=False)
    """The type and message of the error it raised — empty when it answered."""
    simulated: bool = field(default=False, compare=False)
    """Whether a `Simulation` stood for the dependency in this call."""

    def __str__(self) -> str:
        """`notifier.welcome({"member_name": "Ana"}) simulated: MailServerDown: queue full`"""
        given = json.dumps(self.arguments, ensure_ascii=False, default=str)
        ended = f": {self.failure}" if self.failure else ""
        return (
            f"{self.dependency}.{self.method}({given}){' simulated' * self.simulated}{ended}"
        )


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
    """What the context held: when it ended — who acted, as access resolved them, the tenant,
    the language and whatever the project put there —, or when it started while it runs."""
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
    units: dict[str, str] = field(default_factory=dict)
    """What each instrument of `measured` counts in, by its name — `s`, `BOB`, `{invoice}`."""
    statements: list[FlowStatement] = field(default_factory=list)
    """The SQL it ran on the databases the recorder watches, in order — its own, not those of
    the use cases it called."""
    logs: list[FlowLog] = field(default_factory=list)
    """What it logged while it ran, in order — its own, not those of the use cases it called."""
    calls: list[FlowCall] = field(default_factory=list)
    """The calls it made on the watched dependencies of its service, in order — its own, not
    those of the use cases it called."""

    @property
    def denied(self) -> bool:
        """Whether access refused it."""
        return self.failure_kind in ACCESS_REFUSALS

    @property
    def actor(self) -> str:
        """Who acted, as access resolved them — empty when nobody was identified."""
        return str(self.context.get("user_id") or "")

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
                {
                    "instrument": name,
                    "labels": labels,
                    "value": value,
                    "unit": self.units.get(name, ""),
                }
                for name, labels, value in self.measured
            ],
            "statements": [
                {
                    "sql": one.sql,
                    "rows": one.rows,
                    "milliseconds": one.milliseconds,
                    "failure": one.failure,
                }
                for one in self.statements
            ],
            "logs": [
                {"level": one.level, "event": one.event, "fields": one.fields}
                for one in self.logs
            ],
            "calls": [
                {
                    "dependency": one.dependency,
                    "method": one.method,
                    "arguments": one.arguments,
                    "answer": one.answer,
                    "failure": one.failure,
                    **({"simulated": True} if one.simulated else {}),
                }
                for one in self.calls
            ],
            "started_at": self.started_at.isoformat(),
            "milliseconds": self.milliseconds,
        }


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
    def writes(self) -> list[str]:
        """The use cases that wrote on a watched database, in order — what an action changed,
        without the reads around it."""
        return [
            step.use_case
            for step in self.steps
            if any(WRITING.match(one.sql) and not one.failure for one in step.statements)
        ]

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

    def only(self, use_case: type | str) -> FlowStep:
        """The one step of `use_case`; refused, with the whole flow, when there is none or there
        are several."""
        found = self.of(use_case)
        if len(found) != 1:
            name = use_case if isinstance(use_case, str) else use_case.__name__
            raise AssertionError(f"{name} ran {len(found)} times, not once, in:\n{self}")
        return found[0]

    def _depths(self) -> list[int]:
        """How deep each step is: under the one that called it, `0` when none of the flow did.
        Whichever comes first: the clocks of two services do not agree."""
        caller_of = {step.execution_id: step.causation_id for step in self.steps}

        def callers(execution_id: str) -> int:
            above: list[str] = []
            caller = caller_of[execution_id]
            while caller in caller_of and caller not in above:
                above.append(caller)
                caller = caller_of[caller]
            return len(above)

        return [callers(step.execution_id) for step in self.steps]

    @property
    def outline(self) -> list[str]:
        """Which use case called which, in order: each two spaces under its caller — what a test
        compares to say who caused what, across services too.

            ["shop.CommandPayOrder", "  billing.CommandIssueInvoice"]
        """
        return [
            f"{'  ' * depth}{step.use_case}"
            for step, depth in zip(self.steps, self._depths(), strict=True)
        ]

    def __str__(self) -> str:
        """The flow as a person reads it: each use case under the one that called it, with who
        acted and how it ended, and below it the calls it made.

        members.CommandRegisterMember by ana: completed
          billing.CommandOpenAccount by ana: failed — MailServerDown: queue full
            > notifier.welcome({"member_name": "Ana"}) simulated: MailServerDown: queue full
        """
        lines: list[str] = []
        for step, depth in zip(self.steps, self._depths(), strict=True):
            by = f" by {step.actor}" if step.actor else ""
            failure = f" — {step.failure}" if step.failure else ""
            lines.append(f"{'  ' * depth}{step.use_case}{by}: {step.outcome}{failure}")
            lines.extend(f"{'  ' * (depth + 1)}> {call}" for call in step.calls)
        return "\n".join(lines) or "(no use case ran)"

    def as_json(self) -> dict[str, Any]:
        """The flow as JSON values: its correlations and its steps."""
        return {
            "correlation_ids": self.correlation_ids,
            "steps": [step.as_json() for step in self.steps],
        }

    def for_snapshot(self, leaving_out: Collection[str] = ()) -> list[dict[str, Any]]:
        """The steps with what changes on every run left out or masked — ids, moments, versions
        taken from the clock, tokens, durations — and each step's caller named by its position,
        so the same behaviour gives the same value on every run and a regression shows as a
        difference. `leaving_out` names the fields the project itself fills with something new on
        every run — a random code of its own —, at any depth; from a server's flow, the
        `statements` too: SQLAlchemy reads again a record Python collected, and only a
        `TestEnvironment` holds that still.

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
            one["statements"] = [statement.sql for statement in step.statements]
            for measure in one["measured"]:
                if measure["unit"] in _UNITS_OF_TIME:
                    measure["value"] = "<duration>"
            written.append(masked(one, step.started_at, leaving_out))
        return written
