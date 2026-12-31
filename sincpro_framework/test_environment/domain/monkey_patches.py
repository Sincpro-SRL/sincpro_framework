"""`MonkeyPatch`: what one method of a dependency does instead of its own, for one test run.

In this process, any function:

    MonkeyPatch(method=gateway.charge_payment, replacement=reject_large_payments)

From anywhere, a behavior — what travels as data:

    MonkeyPatch(method=gateway.charge_payment, behavior=RaiseError(ErrorKind.TIMEOUT))

Context: a method has one patch at a time — a new one takes the place of the one before, and counts
from zero. Several behaviors in order are one patch: `SequentialBehaviors`.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import Discriminator


class ErrorKind(StrEnum):
    """The errors any dependency may raise, whatever library it stands on."""

    TIMEOUT = "timeout"
    CONNECTION_ERROR = "connection_error"
    UNEXPECTED_ERROR = "unexpected_error"


class LogLevel(StrEnum):
    """The level `LogCall` logs a call with."""

    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class BehaviorKind(StrEnum):
    """What a patched method does: the word that tells one behavior from another as JSON."""

    RETURN_RESPONSE = "return_response"
    RAISE_ERROR = "raise_error"
    DELAY_RESPONSE = "delay_response"
    CALL_ORIGINAL = "call_original"
    LOG_CALL = "log_call"
    PAUSE_CALL = "pause_call"
    PYTHON_EXPRESSION = "python_expression"
    PYTHON_FUNCTION = "python_function"
    SEQUENTIAL_BEHAVIORS = "sequential_behaviors"


@dataclass(frozen=True)
class ReturnResponse[Response]:
    """Answers `response`, read as what the method says it answers."""

    response: Response
    kind: Literal[BehaviorKind.RETURN_RESPONSE] = BehaviorKind.RETURN_RESPONSE


@dataclass(frozen=True)
class RaiseError:
    """Raises an error: an `ErrorKind`, or the name of one of the dependency's own."""

    error: ErrorKind | str
    message: str = ""
    kind: Literal[BehaviorKind.RAISE_ERROR] = BehaviorKind.RAISE_ERROR


@dataclass(frozen=True)
class DelayResponse:
    """Waits, then runs the method."""

    seconds: float
    kind: Literal[BehaviorKind.DELAY_RESPONSE] = BehaviorKind.DELAY_RESPONSE


@dataclass(frozen=True)
class CallOriginal:
    """Runs the method: a step of `SequentialBehaviors`."""

    kind: Literal[BehaviorKind.CALL_ORIGINAL] = BehaviorKind.CALL_ORIGINAL


@dataclass(frozen=True)
class LogCall:
    """Runs the method and logs its arguments, its response and how long it took."""

    level: LogLevel = LogLevel.INFO
    kind: Literal[BehaviorKind.LOG_CALL] = BehaviorKind.LOG_CALL


@dataclass(frozen=True)
class PauseCall:
    """Stops before running the method until the test resumes `pause_name`; raises when it is not
    resumed in time."""

    pause_name: str
    maximum_seconds: float = 10.0
    kind: Literal[BehaviorKind.PAUSE_CALL] = BehaviorKind.PAUSE_CALL


@dataclass(frozen=True)
class PythonExpression:
    """Answers what a Python lambda answers. It is read, never executed: it reaches its arguments,
    plain values and `raise_error`, `write_log`, `call_original`, and nothing else.

    PythonExpression('lambda request: {"approved": request.amount < 100}')
    """

    source: str
    kind: Literal[BehaviorKind.PYTHON_EXPRESSION] = BehaviorKind.PYTHON_EXPRESSION


@dataclass(frozen=True)
class PythonFunction:
    """Runs a whole Python function, `def replacement(…)`, with everything Python has, and
    `raise_error`, `write_log` and `call_original`. Accepted only where the configuration allows
    it, never on qa or staging."""

    source: str
    kind: Literal[BehaviorKind.PYTHON_FUNCTION] = BehaviorKind.PYTHON_FUNCTION


type SingleBehavior = Annotated[
    ReturnResponse[Any]
    | RaiseError
    | DelayResponse
    | CallOriginal
    | LogCall
    | PauseCall
    | PythonExpression
    | PythonFunction,
    Discriminator("kind"),
]


@dataclass(frozen=True)
class SequentialBehaviors:
    """One behavior for each call, in order; the last one for every call after."""

    behaviors: list[SingleBehavior]
    kind: Literal[BehaviorKind.SEQUENTIAL_BEHAVIORS] = BehaviorKind.SEQUENTIAL_BEHAVIORS


type Behavior = Annotated[
    ReturnResponse[Any]
    | RaiseError
    | DelayResponse
    | CallOriginal
    | LogCall
    | PauseCall
    | PythonExpression
    | PythonFunction
    | SequentialBehaviors,
    Discriminator("kind"),
]


@dataclass(frozen=True)
class MonkeyPatch[Response]:
    """A patch on one method: a `replacement`, or a `behavior`."""

    method: Callable[..., Response]
    """The method itself, read from the environment: `dependencies.payment_gateway.charge`."""
    behavior: (
        ReturnResponse[Response]
        | RaiseError
        | DelayResponse
        | CallOriginal
        | LogCall
        | PauseCall
        | PythonExpression
        | PythonFunction
        | SequentialBehaviors
        | None
    ) = None
    replacement: Callable[..., Response] | None = None
    maximum_calls: int | None = None
    """How many calls it stands for; the method runs again after. Every one when `None`."""
    must_be_used: bool = True
    """Whether the test run fails when no call ever reached it."""


@dataclass(frozen=True)
class Outage:
    """Every method of a bounded context, or of one dependency, raising the same error: the service
    behind it is down.

        Outage(environment.proxy.dependencies.payments, error=ErrorKind.CONNECTION_ERROR)
    """

    dependencies: Any
    """`environment.proxy.dependencies.<bounded_context>`, or one dependency of it."""
    error: ErrorKind | str
    message: str = ""


@dataclass(frozen=True)
class MethodReference:
    """Which method of which dependency of which bounded context."""

    bounded_context: str
    dependency: str
    method: str

    def __str__(self) -> str:
        return f"{self.bounded_context}.{self.dependency}.{self.method}"


@dataclass
class PlacedMonkeyPatch:
    """A patch as every process of the application reads it."""

    patch_id: str
    reference: MethodReference
    behavior: Behavior | None
    """`None` for a replacement: a function only the process it was given to can run."""
    maximum_calls: int | None
    must_be_used: bool
    applied_by: str
    applied_at: str
    outage: str = ""
    """What went down with it, when it is one of the methods of an `Outage`."""
    problems: list[str] = field(default_factory=list)

    @property
    def described(self) -> str:
        return "replacement" if self.behavior is None else self.behavior.kind
