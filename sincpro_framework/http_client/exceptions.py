"""What a call to another service over HTTP raises — beside `ServiceUnavailableError` (it was not
reached, or did not answer) and `OutcomeUnknownError` (it took a write and did not answer)."""

from datetime import timedelta
from typing import TYPE_CHECKING

from sincpro_framework.exceptions import (
    ExternalServiceError,
    OutcomeUnknownError,
    ProgrammingError,
    ServiceUnavailableError,
)

if TYPE_CHECKING:
    import httpx  # pyright: ignore[reportMissingImports]


class HttpStatusError(ExternalServiceError):
    """The service answered a failure: `response` is what it said, `status` its code.

    To whoever called this process it is this service's failure, never its own: a 404 of the bank is
    not a `NOT_FOUND` of the use case that asked it, nor a 401 a reason for its caller to sign in. A
    use case that means it so reads `status` and raises its own.
    """

    def __init__(
        self, message: str, response: "httpx.Response", retry_after: timedelta | None = None
    ) -> None:
        super().__init__(message)
        self.response = response
        self.status = response.status_code
        self.retry_after = retry_after
        """What its `Retry-After` header asks to wait; `None` when it asks nothing."""


class HttpServiceUnavailable(HttpStatusError, ServiceUnavailableError):
    """The service said it cannot attend for now — 429, 502, 503, 504. Retry later."""


class HttpOutcomeUnknown(HttpStatusError, OutcomeUnknownError):
    """A gateway on the way gave up on a write — 502, 504 —: the service may have done it. Verify,
    or repeat it with an idempotency key."""
