"""What calling another service through its generated client raises."""

from sincpro_framework.common.failures import Problem
from sincpro_framework.exceptions import (
    ExternalServiceError,
    FailureKind,
    OutcomeUnknownError,
    ProgrammingError,
    ServiceUnavailableError,
)


class OperationFailed(ExternalServiceError):
    """The service answered a failure: `problem` is what it said of it — its `kind`, its stable
    `reason`, the `next_step`, the fields it refused (`errors`).

    To whoever called this process it is this service's failure, never its own: a `NOT_FOUND`
    of billing is not a `NOT_FOUND` of the use case that asked billing. A use case that means it
    so translates it.
    """

    def __init__(self, operation: str, problem: Problem) -> None:
        refused = "".join(f"\n  {one.pointer}: {one.detail}" for one in problem.errors)
        super().__init__(
            f"{operation} answered {problem.status} {problem.reason}: "
            f"{problem.detail or problem.title}{refused}"
        )
        self.operation = operation
        self.problem = problem


__all__ = [
    "FailureKind",
    "OperationFailed",
    "OutcomeUnknownError",
    "ProgrammingError",
    "ServiceUnavailableError",
]
