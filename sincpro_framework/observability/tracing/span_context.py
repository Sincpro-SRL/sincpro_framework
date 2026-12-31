"""
FrameworkSpanContext — context manager returned by BoundedContext.with_trace().

Responsibilities:
  1. Log correlation: binds trace_id/span_id to the shared LoggerProxy so all
     internal bus logs carry those fields automatically.
  2. Framework context: publishes trace_id/span_id on the isolated overlay
     so Feature/ApplicationService can read them via self.context.get("trace_id").
  3. OTel context (when installed): attaches a parent span context so all bus
     spans become children of the correct parent trace.

All OTel imports are deferred inside methods — the module is always importable
regardless of whether opentelemetry is installed.

    with billing.with_trace(carrier=request.headers):    # W3C traceparent of the caller
        billing(CommandIssueInvoice(...))                # its spans join the caller's trace
    with billing.with_trace():                           # a root span named after the bus
        ...
    with billing.with_parent_trace():                    # the host's active span, adopted
        ...

Which one is chosen, first match wins: no OTel → the ids given, else UUIDs; `adopt_active`;
a `carrier`; an explicit `trace_id`; else a new root span.
"""

from typing import TYPE_CHECKING, Any, Literal, Mapping
from uuid import uuid4

from sincpro_framework.context import FrameworkContext
from sincpro_framework.observability.domain import ObservabilityIdentity
from sincpro_framework.observability.tracing.setup import OTEL_AVAILABLE, tracer_for

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext

SPAN_ID_LENGTH = 16
"""How many hex digits a span id has, on a W3C `traceparent` and in OpenTelemetry."""


class FrameworkSpanContext:
    """Context manager that sets up tracing for a BoundedContext execution block."""

    def __init__(
        self,
        bounded_context: "BoundedContext",
        identity: ObservabilityIdentity,
        trace_id: str | None = None,
        span_id: str | None = None,
        carrier: Mapping[str, Any] | None = None,
        adopt_active: bool = False,
    ) -> None:
        """Store how the trace is to be found — nothing is attached until `__enter__`.

            FrameworkSpanContext(billing, identity, carrier=request.headers)
                ->  the carrier stored; no root span, no OTel token, no logger binding yet
            FrameworkSpanContext(billing, identity, adopt_active=True)
                ->  on `__enter__`, the host's active span is read, never replaced

        What `__enter__` attaches — the OTel token, the root span, the logger's and the
        framework's context blocks — starts empty, for `__exit__` to undo."""
        self.bounded_context = bounded_context
        self._identity = identity
        self._trace_id = trace_id
        self._span_id = span_id
        self._carrier = carrier
        self._adopt_active = adopt_active

        self._otel_token: Any = None
        self._root_span: Any = None
        self._log_context: Any = None
        self._framework_context: FrameworkContext | None = None

    # ------------------------------------------------------------------
    # Context manager protocol
    # ------------------------------------------------------------------

    def __enter__(self) -> "BoundedContext":
        """Open the block: answer the bus, its executions now on the resolved trace.

        1. The trace is resolved, and the OTel context attached when there is one to attach.
        2. The logger shared by every bus of the framework binds `trace_id`/`span_id`; if that
           fails, the OTel context just attached is undone before re-raising.
        Final: a framework context holding `trace_id`/`span_id`, for `self.context` to read.
        """
        resolved_trace_id, resolved_span_id = self._setup_trace_context()

        # Bind to shared LoggerProxy — propagates to FeatureBus,
        # ApplicationServiceBus and FrameworkBus automatically because they all
        # share the same LoggerProxy instance.
        self._log_context = self.bounded_context.logger.context(
            trace_id=resolved_trace_id, span_id=resolved_span_id
        )
        try:
            self._log_context.__enter__()
        except Exception:
            # Logger failed — clean up the OTel context we already attached so
            # it doesn't leak into subsequent requests on this worker thread.
            self._cleanup_otel()
            raise

        # Make trace_id/span_id available inside Feature/ApplicationService
        # via self.context.get("trace_id") without any extra imports.
        self._framework_context = FrameworkContext(
            self.bounded_context,
            {"trace_id": resolved_trace_id, "span_id": resolved_span_id},
        )
        self._framework_context.__enter__()

        return self.bounded_context

    def _cleanup_otel(self) -> None:
        """Detach the OTel context token and end the root span if present.

        Called on __enter__ failure so the OTel context doesn't leak into
        subsequent requests on this worker thread.
        """
        if OTEL_AVAILABLE:
            import opentelemetry.context

            if self._root_span is not None:
                self._root_span.end()
                self._root_span = None
            if self._otel_token is not None:
                opentelemetry.context.detach(self._otel_token)
                self._otel_token = None

    def _end_root_span(self, error_type: Any, error: Any) -> None:
        """End the root span. A processor that fails here must not stop the cleanup."""
        if not OTEL_AVAILABLE or self._root_span is None:
            return
        try:
            if error_type is not None:
                from opentelemetry.trace import StatusCode

                self._root_span.set_status(StatusCode.ERROR, str(error))
            self._root_span.end()
        except Exception:
            return

    def _detach_otel_context(self) -> None:
        """Detach the token even if ending the span blew up — otherwise the context
        leaks into the next request served by this worker."""
        if not OTEL_AVAILABLE or self._otel_token is None:
            return
        try:
            import opentelemetry.context

            opentelemetry.context.detach(self._otel_token)
        except Exception:
            return

    def __exit__(self, error_type: Any, error: Any, traceback: Any) -> Literal[False]:
        """Close the block in the reverse order, each step shielded from the one before: the
        root span ends (in error when the block raised), the OTel context is detached, the
        logger unbinds, the framework context closes. Never swallows the block's exception."""
        self._end_root_span(error_type, error)
        self._detach_otel_context()

        if self._log_context is not None:
            try:
                self._log_context.__exit__(error_type, error, traceback)
            except Exception:
                pass

        if self._framework_context is not None:
            self._framework_context.__exit__(error_type, error, traceback)

        return False

    # ------------------------------------------------------------------
    # Internal helpers — each case is isolated, OTel imports are deferred
    # ------------------------------------------------------------------

    def _setup_from_active_span(self) -> tuple[str, str]:
        """Read trace context from the currently active OTel span.

        Does NOT create a new span or attach a new OTel context — it only reads
        the span that is already active (set by Odoo, FastAPI, Celery, etc.) so
        that logs emitted inside this block carry the same trace_id/span_id as
        the host application's active span.

        DTO spans produced by the bus become direct children of the active span
        because OTel's contextvars propagation is untouched.

        Falls back to UUID-based correlation when no valid span is active.
        """
        import opentelemetry.trace

        span_context = opentelemetry.trace.get_current_span().get_span_context()
        if span_context.is_valid:
            return format(span_context.trace_id, "032x"), format(span_context.span_id, "016x")
        return str(uuid4()), str(uuid4())

    def _setup_root_span(self) -> tuple[str, str]:
        """Create a root container span for this execution block.

        The span name is the bus name; its ``service.name`` comes from this bus's
        own provider, so the root span and the DTO spans below it report the same
        identity even when the host application registered OTel first.

        All bus spans (FeatureBus, ApplicationServiceBus) become its children
        because OTel uses contextvars to propagate the active span automatically.

        This ensures trace_id in logs matches the OTel trace_id in exported spans.
        """
        import opentelemetry.context
        import opentelemetry.trace

        tracer = tracer_for(self._identity.bounded_context)
        if tracer is None:
            return str(uuid4()), str(uuid4())
        self._root_span = tracer.start_span(self._identity.bounded_context)
        opened = opentelemetry.trace.set_span_in_context(self._root_span)
        self._otel_token = opentelemetry.context.attach(opened)

        span_context = self._root_span.get_span_context()
        if span_context.is_valid:
            return format(span_context.trace_id, "032x"), format(span_context.span_id, "016x")

        # OTel installed but provider is no-op (no SDK configured) →
        # fall back to UUID-based correlation so logs always have trace_id.
        return str(uuid4()), str(uuid4())

    def _setup_from_carrier(self) -> tuple[str, str]:
        """Extract W3C traceparent from carrier headers and attach context."""
        import opentelemetry.context
        import opentelemetry.trace
        from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

        carried = TraceContextTextMapPropagator().extract(carrier=self._carrier)
        span = opentelemetry.trace.get_current_span(carried)
        span_context = span.get_span_context()

        if span_context.is_valid:
            self._otel_token = opentelemetry.context.attach(carried)
            return format(span_context.trace_id, "032x"), format(span_context.span_id, "016x")

        # Extraction failed (missing / invalid header) — fall back to a fresh root span
        return self._setup_root_span()

    def _setup_from_explicit_ids(self, trace_id: str) -> tuple[str, str]:
        """The spans of the block join `trace_id`, under `span_id` — under one of its own when
        only the trace is known. Ids that are not hex correlate the logs alone."""
        import opentelemetry.context
        import opentelemetry.trace

        span_id = self._span_id or uuid4().hex[:SPAN_ID_LENGTH]
        try:
            from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags

            span_context = SpanContext(
                trace_id=int(trace_id, 16),
                span_id=int(span_id, 16),
                is_remote=True,
                trace_flags=TraceFlags(TraceFlags.SAMPLED),
            )
            opened = opentelemetry.trace.set_span_in_context(NonRecordingSpan(span_context))
            self._otel_token = opentelemetry.context.attach(opened)
        except ValueError:
            # IDs are not hex (e.g. plain UUIDs from sincpro_log) — skip OTel
            # attachment; log correlation still works with the provided strings.
            pass
        return trace_id, span_id

    def _setup_trace_context(self) -> tuple[str, str]:
        """Resolve trace_id/span_id and attach OTel context when available."""
        if not OTEL_AVAILABLE:
            if self._carrier is not None:
                import warnings

                warnings.warn(
                    "with_trace(carrier=...) was called but opentelemetry is not installed. "
                    "The carrier will be ignored and new trace IDs will be generated. "
                    "Install sincpro_framework[opentelemetry] to enable W3C trace propagation.",
                    RuntimeWarning,
                    stacklevel=3,
                )
            return self._trace_id or str(uuid4()), self._span_id or str(uuid4())

        if self._adopt_active:
            return self._setup_from_active_span()

        if self._carrier is not None:
            return self._setup_from_carrier()

        if self._trace_id is not None:
            return self._setup_from_explicit_ids(self._trace_id)

        return self._setup_root_span()
