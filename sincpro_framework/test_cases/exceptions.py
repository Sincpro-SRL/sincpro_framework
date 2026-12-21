"""The errors of test cases: a use case that answered a failure through a test client, and a test
case written against a client that cannot carry it."""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from sincpro_framework.exceptions import ProgrammingError

if TYPE_CHECKING:
    from sincpro_framework.common.failures import Problem
    from sincpro_framework.context import EntrypointKind


class ProblemError(Exception):
    """The use case answered a failure — the RFC 9457 `Problem` every wire tells, the same
    whichever client sent it, so a test asserts it once for all of them.

        with pytest.raises(ProblemError) as raised:
            client(CommandCollect(member_id="M-1", dues=4), ResponseCollect, counter)
        assert raised.value.problem.kind is FailureKind.DOMAIN

    Context: not a failure of the framework — what the system answered, seen from the test, as
    `httpx.HTTPStatusError` is to an HTTP client. `told` is the failure as the wire sent it (a
    REST body, a JSON-RPC `data`, an MCP tool's structured content), for the members a wire adds
    of its own.
    """

    def __init__(
        self, entrypoint: "EntrypointKind", problem: "Problem", told: Mapping[str, Any]
    ):
        self.entrypoint = entrypoint
        self.problem = problem
        self.told = dict(told)
        detail = f": {problem.detail}" if problem.detail else ""
        super().__init__(
            f"{entrypoint} answered a failure — {problem.kind} ({problem.reason}){detail}"
        )


__all__ = ["ProblemError", "ProgrammingError"]
