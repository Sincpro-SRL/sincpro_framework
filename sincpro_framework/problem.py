"""`Problem`: one failure as every wire tells it — its kind, a stable reason, what the caller reads,
and **what to do next** — built once (`problem_of`) and drawn by each wire in its own encoding:
RFC 9457 on REST, an error's `data` on JSON-RPC, `google.rpc.Status` on gRPC, a tool error on MCP.

    problem_of(InvoiceNotFound("invoice F-9 does not exist"))
    ->  Problem(kind=not_found, reason="INVOICE_NOT_FOUND", title="Not found", status=404,
                detail="invoice F-9 does not exist", next_step=do_not_retry,
                guidance="What the request names does not exist: …", retryable=False)

Context: the defaults are the kind's — its title, its HTTP status, its next step and guidance
(`NEXT_STEP_OF`). An error changes what it means without any table to edit:

    class InvoiceNotFound(ClientError):
        failure_kind = FailureKind.NOT_FOUND                     what kind it is
        next_step = NextStep.FIX_REQUEST                         what the caller does
        guidance = "Check the invoice number on the printed copy."

        def refine_problem(self, problem: Problem) -> Problem:   anything else
            return problem.model_copy(update={"extensions": {"number": self.number}})

An error a project does not own (a library's) is translated into one of its own by an error
handler of the bus — the one place a project maps a failure. Nothing of a failure that is not
written for the caller (`said_to_the_caller`) is told: no detail, its kind as its reason.
"""

from collections.abc import Iterable, Sequence
from datetime import timedelta
from typing import Any

from pydantic import ValidationError

from sincpro_framework import exceptions
from sincpro_framework.common.failures import (
    GUIDANCE_OF,
    HTTP_STATUS_OF,
    NEXT_STEP_OF,
    TITLE_OF,
    TRACE_ID,
    NextStep,
    failure_reason,
    refined_failure_kind,
    retry_after,
    said_to_the_caller,
)
from sincpro_framework.common.failures.guidance import RETRYABLE_STEPS
from sincpro_framework.common.languages import text_in
from sincpro_framework.context import use_context
from sincpro_framework.context.domain.keys import language_of
from sincpro_framework.sincpro_abstractions import DataTransferObject


def pointer(location: Sequence[Any]) -> str:
    """A validation error's location as a JSON pointer into the DTO (RFC 6901) — where the value
    came from (`body`, `query`, …) dropped, `~` and `/` escaped.

        pointer(("body", "lines", 0, "amount"))  ->  "#/lines/0/amount"
    """
    parts = list(location)
    if parts and parts[0] in ("body", "query", "path", "header", "cookie"):
        parts = parts[1:]
    return "#/" + "/".join(str(one).replace("~", "~0").replace("/", "~1") for one in parts)


class FieldError(DataTransferObject):
    """One field the request got wrong — `pointer` addresses it in the DTO (`#/total`); `rule`
    names the rule that refused it (`Sale.delivery_when_confirmed`) when one did, so a client and
    an agent react to the rule and not to its words."""

    pointer: str
    detail: str
    rule: str | None = None


class Problem(DataTransferObject, ser_json_timedelta="float"):
    """One failure, as every wire tells it — as JSON, `retry_after` is a number of seconds, as
    the `Retry-After` header says it."""

    kind: exceptions.FailureKind
    """What kind of failure — the same word on every wire."""
    reason: str
    """UPPER_SNAKE, stable: what a client switches on — never the text."""
    title: str
    status: int
    """Its HTTP status — what REST answers, and what a route of a project's own answers."""
    detail: str | None = None
    """What the caller reads of this failure — `None` when nothing of it is the caller's."""
    next_step: NextStep
    guidance: str
    """What to do next, in words — for a person or an agent reading it."""
    retryable: bool
    """Whether sending the request again, as it is or on a fresh read, may succeed."""
    retry_after: timedelta | None = None
    """How long to wait first — `None` when waiting does not help."""
    errors: list[FieldError] = []
    """The fields of the request that did not validate."""
    trace_id: str | None = None
    """The trace it failed in: what a person reads to whoever looks into it, and the id its log
    line and its span carry — `None` when no bus reported it, or nothing traces."""
    extensions: dict[str, Any] = {}
    """What the error chose to disclose besides — a missing permission, a step-up, a limit."""

    @classmethod
    def for_kind(
        cls,
        kind: exceptions.FailureKind,
        reason: str | None = None,
        detail: str | None = None,
        errors: Iterable[FieldError] = (),
        **extensions: Any,
    ) -> "Problem":
        """A problem of `kind` with its defaults — title, status, next step, guidance, in the
        language of the call — and what is given; what an entrypoint answers for a failure no
        error raised (a body that does not parse, a route that does not exist).

            Problem.for_kind(FailureKind.INVALID, "UNREADABLE", "the body is not JSON")
        """
        step, language = NEXT_STEP_OF[kind], language_of(use_context())
        return cls(
            kind=kind,
            reason=reason or kind.value.upper(),
            title=text_in(TITLE_OF[kind], language),
            status=HTTP_STATUS_OF[kind],
            detail=detail,
            next_step=step,
            guidance=text_in(GUIDANCE_OF[kind], language),
            retryable=step in RETRYABLE_STEPS,
            errors=list(errors),
            extensions=extensions,
        )

    def body(self) -> dict[str, Any]:
        """The problem as JSON, as RFC 9457 lays it out: its members and, beside them, what its
        error disclosed (`extensions`) — a member with nothing to say left out.

            Problem.for_kind(FailureKind.INVALID, "UNREADABLE", "not JSON").body()
            ->  {"kind": "invalid", "reason": "UNREADABLE", "title": "…", "status": 422,
                 "detail": "not JSON", "next_step": "fix_request", "guidance": "…",
                 "retryable": False}
        """
        told = {**self.model_dump(mode="json", exclude={"extensions"}), **self.extensions}
        return {
            name: value for name, value in told.items() if value not in (None, [], {}, "")
        }


def problem_of(error: Exception) -> Problem:
    """The problem every wire answers `error` with.

        problem_of(InvoiceNotFound("invoice F-9 does not exist"))
        ->  Problem(kind=not_found, reason="INVOICE_NOT_FOUND", status=404,
                    detail="invoice F-9 does not exist", next_step=do_not_retry, …)
        problem_of(RuntimeError("postgres://admin:pw@db"))
        ->  Problem(kind=internal, reason="INTERNAL", status=500, detail=None, …)

    1. The kind (`refined_failure_kind`) gives the defaults (`Problem.for_kind`); the reason is
       the error's class when the caller may read the error, its kind otherwise.
    2. What the caller reads is the error's message only when it was written for the caller.
    3. A request that did not validate names each field; a retryable kind says how long to wait.
    4. The error's `next_step` and `guidance`, when it declares them, take the kind's place; the
       trace is the one the bus that reported it left on the error (`TRACE_ID`).
    Final: the error's `refine_problem(problem)`, when it has one, changes anything else — what
    it answers is the problem when it is one.
    """
    kind = refined_failure_kind(error)
    errors = (
        [
            FieldError(pointer=pointer(one.get("loc", ())), detail=str(one.get("msg", "")))
            for one in error.errors(include_url=False)
        ]
        if isinstance(error, ValidationError)
        else []
    )
    problem = Problem.for_kind(
        kind, failure_reason(error, kind), said_to_the_caller(error), errors
    )
    step = getattr(error, "next_step", None)
    step = step if isinstance(step, NextStep) else problem.next_step
    guidance = getattr(error, "guidance", None)
    problem = problem.model_copy(
        update={
            "retry_after": retry_after(error, kind),
            "next_step": step,
            "retryable": step in RETRYABLE_STEPS,
            "guidance": guidance if isinstance(guidance, str) else problem.guidance,
            "trace_id": getattr(error, TRACE_ID, None),
        }
    )
    refine = getattr(error, "refine_problem", None)
    refined = refine(problem) if callable(refine) else problem
    return refined if isinstance(refined, Problem) else problem
