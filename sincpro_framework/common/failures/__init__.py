"""What a failure is, judged once for whoever tells it: its kind, its stable reason, what of it the
caller may read, how long to wait before a retry, whether it is a fault of the service, and what a
caller does next, in words. `sincpro_framework.problem_of` puts them together for every wire.
"""

from sincpro_framework.common.failures.classification import (
    PERMANENT,
    RETRYABLE,
    TRACE_ID,
    declared_retry_after,
    failure_reason,
    is_fault,
    refined_failure_kind,
    retry_after,
    said_to_the_caller,
)
from sincpro_framework.common.failures.guidance import (
    GUIDANCE_OF,
    HTTP_STATUS_OF,
    NEXT_STEP_OF,
    TITLE_OF,
    NextStep,
)

__all__ = [
    "GUIDANCE_OF",
    "HTTP_STATUS_OF",
    "NEXT_STEP_OF",
    "NextStep",
    "PERMANENT",
    "RETRYABLE",
    "TITLE_OF",
    "TRACE_ID",
    "declared_retry_after",
    "failure_reason",
    "is_fault",
    "refined_failure_kind",
    "retry_after",
    "said_to_the_caller",
]
