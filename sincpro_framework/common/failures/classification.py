"""What a driving adapter is allowed to tell a caller about a failure.

Shared by every wire (JSON-RPC, gRPC, REST, queues): the status code differs per protocol, the
classification, the stable reason and the disclosure policy do not.

    class InvoiceNotFound(ClientError):
        failure_kind = FailureKind.NOT_FOUND        # an error declares a kind of its own

Context: `refined_failure_kind` is the classification every wire (REST, JSON-RPC, gRPC, FastAPI,
queues) and the `ExecutionFailed` event answer with — each wire's table has a row for every kind.
The error says its own kind: every base of `sincpro_framework.exceptions` declares one, so nothing
here knows the components that raise them.
"""

import json
import random
from datetime import timedelta
from typing import Any

from pydantic import TypeAdapter, ValidationError

from sincpro_framework import exceptions
from sincpro_framework.common.naming import upper_snake

RETRYABLE = frozenset(
    {
        exceptions.FailureKind.IN_PROGRESS,
        exceptions.FailureKind.EXHAUSTED,
        exceptions.FailureKind.UNAVAILABLE,
    }
)
"""The kinds a caller retries as they are, after a delay (`retry_after`)."""

PERMANENT = frozenset(
    {
        exceptions.FailureKind.INVALID,
        exceptions.FailureKind.UNAUTHENTICATED,
        exceptions.FailureKind.PERMISSION_DENIED,
        exceptions.FailureKind.NOT_FOUND,
        exceptions.FailureKind.KEY_REUSED,
        exceptions.FailureKind.DOMAIN,
    }
)
"""The kinds that fail the same way on every attempt: a queue consumer dead-letters them, the
forwarding sets them aside at the first failure — trying again only blocks what comes after."""

DEFAULT_RETRY_AFTER = timedelta(seconds=1)
"""How long a caller waits to send again what may succeed, when the error does not say."""
DURATION = TypeAdapter(timedelta)
"""Reads a `retry_after` written as text — the ISO-8601 duration a `timedelta` travels as."""


def refined_failure_kind(error: Exception) -> exceptions.FailureKind:
    """The kind every wire answers a failure with: what the error declares (`failure_kind` on its
    class — every base of `sincpro_framework.exceptions` declares one), a request that did not
    validate as its DTO, and a crash for anything else.

        refined_failure_kind(InvoiceNotFound("F-7"))       ->  FailureKind.NOT_FOUND
        refined_failure_kind(pydantic ValidationError)     ->  FailureKind.INVALID
        refined_failure_kind(KeyError("total"))            ->  FailureKind.INTERNAL

    Context: a declared kind that is not a `FailureKind` value is ignored, not trusted —
    the error is then classified as if it declared nothing.
    """
    declared = getattr(error, "failure_kind", None)
    if isinstance(declared, str):
        try:
            return exceptions.FailureKind(declared)
        except ValueError:
            pass
    if isinstance(error, ValidationError):
        return exceptions.FailureKind.INVALID
    return exceptions.FailureKind.INTERNAL


def said_to_the_caller(error: Exception) -> str | None:
    """What of a failure a client is allowed to read.

    **A `ClientError` or a `DomainError` was written for whoever asked** — "an invoice has to balance" is the
    answer, and hiding it helps nobody. Anything else is the inside of the process, and its
    message routinely carries what must never leave it: a connection string with a password, a
    statement with the value it was filtering on, a path on the server.

        raise OperationalError("SELECT … WHERE token = 'secret'", …, "postgres://admin:hunter2@…")

    That whole string used to reach the client as the error's `data`. The log still gets all of
    it — the host's `logger.exception` runs either way — which is where it belongs.
    """
    caused_inside = (exceptions.ProgrammingError, exceptions.ExternalServiceError)
    return (
        str(error)
        if isinstance(error, exceptions.FrameworkError)
        and not isinstance(error, caused_inside)
        else None
    )


def is_fault(
    error: BaseException,
    ignored: tuple[type[BaseException], ...] = (),
    reported: tuple[type[BaseException], ...] = (),
) -> bool:
    """Whether a failure is a problem of the service — a bug, a service down, an outcome nobody
    knows — or an answer the caller was meant to get: what something not found, refused or
    invalid is. The one rule every signal follows, so none contradicts another:

        fault       GlitchTip, an `error` log line with its traceback, a span in error,
                    `sincpro.fault="true"` on the metrics, `fault=True` on `ExecutionFailed`
        not fault   none of that: an `info` line, `sincpro.fault="false"`

    1. What a bus asked to see (`reported`) is a fault, whatever it is.
    2. What a bus said is traffic (`ignored`) is not.
    Final: a `ClientError` or a `DomainError` — written for whoever asked — is not; anything else
    is: a crash, a `ProgrammingError`, an `ExternalServiceError`.
    """
    if isinstance(error, reported):
        return True
    if isinstance(error, ignored):
        return False
    return not (isinstance(error, Exception) and said_to_the_caller(error) is not None)


def failure_reason(error: Exception, kind: exceptions.FailureKind) -> str:
    """The stable, UPPER_SNAKE reason a client switches on: the error's class when the caller may
    read the error (`InvoiceNotFound` → `INVOICE_NOT_FOUND`), the kind otherwise — the class of
    an inside failure (`OperationalError`) says what runs inside, which is not the caller's.
    """
    if kind == exceptions.FailureKind.INVALID or said_to_the_caller(error) is None:
        return kind.value.upper()
    return upper_snake(type(error).__name__)


def declared_retry_after(error: Exception) -> timedelta | None:
    """What the error itself asks a caller to wait — `None` when it asks nothing that reads as
    a wait.

        declared_retry_after(error with retry_after=30)        ->  timedelta(seconds=30)
        declared_retry_after(error with retry_after="PT25S")   ->  timedelta(seconds=25)
        declared_retry_after(error declaring nothing)          ->  None

    1. The error's `retry_after`, when it has one.
       1.1 Text is read as an ISO-8601 duration — what a `timedelta` travels as, once rebuilt
           from another service; text that is not one reads as nothing.
    2. A `timedelta`, given or read, is the answer as it is.
    3. A number of seconds — not a bool, not negative — becomes a `timedelta`.
    Final: anything else is `None`.
    """
    declared = getattr(error, "retry_after", None)
    if isinstance(declared, str):
        try:
            declared = DURATION.validate_python(declared)
        except ValidationError:
            return None
    if isinstance(declared, timedelta):
        return declared
    if (
        isinstance(declared, (int, float))
        and not isinstance(declared, bool)
        and declared >= 0
    ):
        return timedelta(seconds=declared)
    return None


def retry_after(error: Exception, kind: exceptions.FailureKind) -> timedelta | None:
    """How long a caller waits before retrying — `None` when retrying as it is will not help:
    what the error declares (`declared_retry_after`), a second when it declares nothing.

        retry_after(error with retry_after=30, FailureKind.EXHAUSTED)
            ->  timedelta(seconds=30)
        retry_after(error declaring nothing, FailureKind.IN_PROGRESS)
            ->  timedelta(seconds=1)
        retry_after(InvoiceNotFound("F-7"), FailureKind.NOT_FOUND)   ->  None
    """
    if kind not in RETRYABLE:
        return None
    declared = declared_retry_after(error)
    return DEFAULT_RETRY_AFTER if declared is None else declared


def backoff(
    attempt: int, declared: timedelta | None, factor: float, longest: timedelta, jitter: bool
) -> timedelta:
    """How long to wait before running again a call that failed on attempt `attempt`: what
    the failure declared, as it is — nothing when it declared nothing — and on top a wait of
    its own, a second `factor` times longer each attempt; never longer than `longest`. With
    `jitter` the wait of its own falls at random up to what it grew to (AWS's full jitter):
    callers that failed together never come back together, even when all of them were told
    the same `retry_after`.

        backoff(1, None, 2.0, 30s, jitter=False)          ->  1s
        backoff(3, None, 2.0, 30s, jitter=False)          ->  4s
        backoff(9, None, 2.0, 30s, jitter=False)          ->  30s        the bound
        backoff(2, 18s, 2.0, 60s, jitter=False)           ->  20s        18s declared, 2s its own
        backoff(1, 1s, 2.0, 30s, jitter=True)             ->  at random from 1s to 2s
        backoff(3, None, 2.0, 30s, jitter=True)           ->  at random from 0s to 4s

    Context: one rule for a pipeline's `Retry` and a queue's retry. What a failure declared —
    a `CircuitOpen`'s time left, a `RateLimited`'s turn — is when it may work again, so it is
    waited as it is, never multiplied. The wait of its own grows no further than `longest`
    before it is spread, so the retries at the bound are spread too; its exponent stops at 32,
    so no attempt overflows.
    """
    grown = DEFAULT_RETRY_AFTER.total_seconds() * factor ** min(attempt - 1, 32)
    own = min(grown, longest.total_seconds()) * (random.random() if jitter else 1)
    return min((declared or timedelta(0)) + timedelta(seconds=own), longest)


def json_safe_validation_errors(error: ValidationError) -> list[dict[str, Any]]:
    """Pydantic puts the raw exception in ctx.error for value_error types (any
    ValueObject validate_fn that rejects input). json.dumps on that raises, so the
    error envelope would crash the host instead of returning an invalid-params status.
    """
    return json.loads(json.dumps(error.errors(), default=str))
