"""What exposing a bus refuses on its own: a request that cannot be read, a service that is not ready to
take a call, and a stream of changes on a topic the caller may not hear."""

from sincpro_framework.entrypoints.domain.readiness import ReadinessReport
from sincpro_framework.exceptions import ClientError, FailureKind, ServiceUnavailableError
from sincpro_framework.problem import Problem


class NotReady(ServiceUnavailableError):
    """A readiness check did not pass — answered 503 by every HTTP wire, the failing checks named.

    NotReady(report)  ->  503 {"kind": "unavailable", "reason": "UNAVAILABLE",
                               "detail": "not ready: valkey (did not answer within 1.0s)",
                               "checks": [{"name": "valkey", "ready": false, …}, …], …}
    """

    def __init__(self, report: ReadinessReport) -> None:
        """Say which checks failed, and keep the whole `report`."""
        failing = ", ".join(f"{check.name} ({check.detail})" for check in report.failing())
        super().__init__(f"not ready: {failing}")
        self.report = report

    def refine_problem(self, problem: Problem) -> Problem:
        """The checks are what a probe reads: told, with every check's answer beside."""
        return problem.model_copy(
            update={
                "detail": str(self),
                "extensions": {"checks": self.report.model_dump(mode="json")["checks"]},
            }
        )


class TopicNotFound(ClientError):
    """A stream of changes names a topic no read answers, or one the caller's read does not —
    told as a record the caller cannot read is: 404."""

    failure_kind = FailureKind.NOT_FOUND


class InvalidRequest(ClientError):
    """A request that cannot be read into the values of a DTO: a field of its query string that is not the
    JSON it should be. HTTP answers 400, before anything is validated."""
