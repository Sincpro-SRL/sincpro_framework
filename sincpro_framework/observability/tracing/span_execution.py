"""Open a DTO span and bind its ids and coordinates to the logger. Never raises. Not
GlitchTip's job.

    with span_execution("CreateInvoice", "feature", "billing", logger) as span:
        use_case_span()   ->  span        # where `traces.annotate` writes
        ...               # every log line carries sincpro_context, sincpro_use_case, trace_id
"""

from collections.abc import Mapping
from contextlib import AbstractContextManager, contextmanager, nullcontext
from contextvars import ContextVar
from types import TracebackType
from typing import Any, Generator

from sincpro_framework.common.scoping import ScopedValue
from sincpro_framework.observability.tracing.setup import OTEL_AVAILABLE, tracer_for

_use_case_span: ContextVar[Any] = ContextVar("sincpro_use_case_span", default=None)
"""The span of the use case running now — `None` outside one, or with no tracer. Separate from
OTel's active span: an adapter that opens a span of its own (an HTTP client, a SQL statement) must
not become where the use case's attributes land."""


def use_case_span() -> Any:
    """The span of the use case running now — `None` outside one or without a tracer."""
    return _use_case_span.get()


class _Shielded:
    """A block inside `manager` that `manager` cannot break.

    Entering, exiting and closing are all observability work: a span processor that raises on
    `on_end`, a logger that fails to unbind. None of that may reach the bus: a manager that
    fails to open leaves the block with `None`, one that fails to close is dropped. The block's
    **own** exception always propagates — a failing exporter must never swallow a business
    error, so a suppressing `__exit__` is ignored on purpose.
    """

    __slots__ = ("_manager", "_opened")

    def __init__(self, manager: AbstractContextManager[Any]) -> None:
        """Holds `manager`, not opened yet."""
        self._manager = manager
        self._opened = False

    def __enter__(self) -> Any:
        """What the manager answers; `None` when it fails."""
        try:
            value = self._manager.__enter__()
        except Exception:
            return None
        self._opened = True
        return value

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """Closes the manager it opened; the block's error is raised on whatever it answers."""
        if not self._opened:
            return
        try:
            self._manager.__exit__(kind, error, trace)
        except Exception:
            pass


def _span_for(
    dto_name: str,
    layer: str,
    bounded_context: str,
    attributes: Mapping[str, str],
    use_case: str,
) -> AbstractContextManager[Any]:
    """The span of one use case run, current while its block runs — a block with no span when
    OpenTelemetry is not there.

    Context: named ``context/DTO`` — the service is the artifact, so the bounded context
    shows in the name as an RPC span shows ``service/method``; ``sincpro.context`` carries the
    context and ``sincpro.use_case`` the use case's identity (``context.Class``) for
    filtering.

    With nobody collecting, the tracer answers the span already in play — the caller's, that
    arrived with the call, or none —: there is nothing to make current nor to end."""
    if not OTEL_AVAILABLE:
        return nullcontext()
    try:
        from opentelemetry import trace

        tracer = tracer_for(bounded_context)
        if tracer is None:
            return nullcontext()
        on_span = {"sincpro.layer": layer, "sincpro.use_case": use_case, **attributes}
        if bounded_context:
            on_span["sincpro.instance"] = bounded_context
            on_span["sincpro.context"] = bounded_context
        span = tracer.start_span(
            f"{bounded_context}/{dto_name}" if bounded_context else dto_name,
            attributes=on_span,
        )
        if span is trace.get_current_span():
            return nullcontext(span)
        # The exception is recorded once, by span_error, on the handler that raised it; the
        # error status is the bus's to set (`span_in_error`), and only on a fault.
        return trace.use_span(
            span, end_on_exit=True, record_exception=False, set_status_on_exception=False
        )
    except Exception:
        return nullcontext()


def _log_fields_of(
    span: Any, logger: Any, coordinates: Mapping[str, str]
) -> AbstractContextManager[Any]:
    """The execution's coordinates on every line inside it, with or without a tracer; the
    span's ids beside them when there is one."""
    try:
        fields = dict(coordinates)
        if OTEL_AVAILABLE and span is not None:
            span_context = span.get_span_context()
            if span_context.is_valid:
                fields["trace_id"] = format(span_context.trace_id, "032x")
                fields["span_id"] = format(span_context.span_id, "016x")
        return logger.context(**fields)
    except Exception:
        return nullcontext()


@contextmanager
def span_execution(
    dto_name: str,
    layer: str,
    bounded_context: str,
    logger: Any,
    attributes: Mapping[str, str] | None = None,
    use_case: str = "",
) -> Generator[Any, None, None]:
    """`use_case` is the identity the span and the log lines carry — `dto_name` when none is
    given (a cron names itself).

        with span_execution("CreateInvoice", "feature", "billing", logger,
                            {"sincpro.outcome": "ok"}, "billing.CreateInvoice") as span:
            ...   ->  span "billing/CreateInvoice": sincpro.layer="feature",
                      sincpro.use_case="billing.CreateInvoice", sincpro.context="billing", …
                      every line: sincpro_use_case, sincpro_layer, sincpro_context,
                      trace_id, span_id
        with span_execution("nightly_close", "cron", "", logger) as span:
            ...   ->  span "nightly_close"; the lines carry no sincpro_context

    The span is `None` without a tracer — the lines still carry the coordinates; the span
    and the logger binding are shielded, so neither can break the block or hide its error."""
    use_case = use_case or dto_name
    coordinates = {"sincpro_use_case": use_case, "sincpro_layer": layer}
    if bounded_context:
        coordinates["sincpro_context"] = bounded_context
    with (
        _Shielded(
            _span_for(dto_name, layer, bounded_context, attributes or {}, use_case)
        ) as span,
        ScopedValue(_use_case_span, span),
        _Shielded(_log_fields_of(span, logger, coordinates)),
    ):
        yield span
