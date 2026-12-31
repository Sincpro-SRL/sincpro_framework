"""REST, on FastAPI — the `[rest]` extra. The generated routers `RestGateway` builds, and the pieces
a route of the project's uses to run the exact same path.

    from sincpro_framework.entrypoints.adapters.rest import bus_call

Context: FastAPI is imported only here — importing the framework, or the `rest` a use case is
declared with, never needs it.
"""

REST_MISSING = "FastAPI is not installed. Install with: pip install sincpro-framework[rest]"

try:
    import fastapi  # noqa: F401
except ImportError as error:  # pragma: no cover - tests/core/test_core_without_extras.py
    raise ImportError(REST_MISSING) from error

from sincpro_framework.entrypoints.adapters.rest.calling import (
    IDEMPOTENCY_KEY,
    BusCall,
    RequestContext,
    acting_credentials,
    bus_call,
    request_context,
)
from sincpro_framework.entrypoints.adapters.rest.exceptions import IdempotencyKeyMissing
from sincpro_framework.entrypoints.adapters.rest.problems import (
    PROBLEM_JSON,
    ProblemMiddleware,
    failure_answer,
    install_problem_handlers,
)
from sincpro_framework.entrypoints.adapters.rest.wire import (
    RestWire,
    operation_extra,
    problem_responses,
)

__all__ = [
    "IDEMPOTENCY_KEY",
    "PROBLEM_JSON",
    "BusCall",
    "RestWire",
    "IdempotencyKeyMissing",
    "ProblemMiddleware",
    "RequestContext",
    "acting_credentials",
    "bus_call",
    "failure_answer",
    "install_problem_handlers",
    "operation_extra",
    "problem_responses",
    "request_context",
]
