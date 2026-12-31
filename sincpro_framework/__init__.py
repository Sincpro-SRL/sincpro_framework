"""sincpro_framework — each bounded context of a service as one object that answers its use cases,
with what every service needs around it: the execution's context, persistence, events, caching,
observability and transports.

    from sincpro_framework import BoundedContext, Feature, DataTransferObject

    billing = BoundedContext("billing")

    @billing.feature(CommandIssueInvoice)
    class IssueInvoice(Feature):
        def execute(self, dto: CommandIssueInvoice) -> ResponseInvoice: ...

    billing(CommandIssueInvoice(total=100))

    @cache.ttl(timedelta(minutes=5))           the service's cache, beside each one's own

    problem_of(error)                          a failure as every wire tells it — kind, reason,
                                               status, what to do next — for a route of one's own

The top level holds what nearly every project imports; each component has its own package
(`sincpro_framework.context` — where `store_context_in` lives —, `.ddd`, `.pipelines`,
`.data_layer.store`, `.data_layer.caching`, …).
"""

from .bounded_context import BoundedContext
from .bus_pipeline.interceptors import CallNext, Interceptor
from .common.failures import NextStep
from .data_layer.caching.entrypoint.facades import cache, idempotency
from .exceptions import (
    ClientError,
    ExternalServiceError,
    FailureKind,
    FrameworkError,
    OutcomeUnknownError,
    ProgrammingError,
    ServiceUnavailableError,
)
from .problem import Problem, problem_of
from .sincpro_abstractions import (
    ApplicationService,
    DataTransferObject,
    DryRunnable,
    Feature,
    ImmutableDataTransferObject,
    Preview,
    ReadOnly,
)
from .sincpro_logger import logger

__all__ = [
    "ApplicationService",
    "ClientError",
    "CallNext",
    "DataTransferObject",
    "DryRunnable",
    "ExternalServiceError",
    "FailureKind",
    "FrameworkError",
    "ImmutableDataTransferObject",
    "Interceptor",
    "NextStep",
    "OutcomeUnknownError",
    "Preview",
    "Problem",
    "ProgrammingError",
    "ReadOnly",
    "ServiceUnavailableError",
    "Feature",
    "BoundedContext",
    "cache",
    "idempotency",
    "logger",
    "problem_of",
]
