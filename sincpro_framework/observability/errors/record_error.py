"""Send one exception to GlitchTip. Never raises. Does not touch spans.

**What is reported is a fault** (`common.failures.is_fault`, the rule every signal follows). A
`ClientError` or a `DomainError` was written for whoever asked — the caller sent something wrong,
a rule of the business said no — so it is an answer, not a bug: left out of GlitchTip by default.
A crash, a `ProgrammingError`, a service that did not answer are reported. A bus says more:
`ignore_sentry_exceptions(...)` excludes others, `report_sentry_exceptions(...)` brings back one
it wants to see.
"""

from enum import StrEnum
from typing import Any, Mapping

from sincpro_framework.common.failures.classification import is_fault
from sincpro_framework.observability import correlation
from sincpro_framework.observability.domain import (
    UNKNOWN,
    ObservabilityIdentity,
    framework_identity,
)
from sincpro_framework.observability.errors import setup
from sincpro_framework.observability.tracing.setup import current_otel_context


class ErrorKind(StrEnum):
    """Whose error it is: raised by the project's code, or by how the bus was put together."""

    INSTANCE = "instance"
    FRAMEWORK = "framework"


IgnoredExceptions = tuple[type[Exception], ...]


def _tag_correlation(
    scope: Any, error: Exception, use_case: str, identity: ObservabilityIdentity, outcome: str
) -> None:
    """Tag the event with what the spans, the metrics and the logs say about the same run —
    service, version, release, context, use case, outcome and error type — and its trace.

    Context: an issue in GlitchTip must lead to its trace in Tempo and to its series in
    Prometheus; the same names on every signal are what make that a lookup. Sentry would put a
    trace id of its own in `contexts.trace`, so the OpenTelemetry one is set first. An empty
    value is left off, never tagged blank.
    """
    tags = {
        "service_name": identity.service_name,
        "service_version": identity.service_version,
        "release": identity.release if identity.artifact != UNKNOWN else "",
        "sincpro.version": identity.service_version,
        "sincpro.context": identity.bounded_context,
        "sincpro.use_case": use_case,
        "sincpro.outcome": outcome,
        "error.type": type(error).__name__,
    }
    ids = current_otel_context()
    if ids:
        tags["trace_id"] = ids["trace_id"]
        # Sentry fills `contexts.trace` with an id of its own only when it is absent.
        scope.set_context("trace", {"trace_id": ids["trace_id"], "span_id": ids["span_id"]})
    for key, value in tags.items():
        if value:
            scope.set_tag(key, value)


def _tag_execution(scope: Any) -> None:
    """The execution's context on the event: its tenant, and every key it carries
    as a tag; `user_id` also as the event's user, so an issue says how many users it hit."""
    keys = correlation.execution_keys()
    for key, value in keys.items():
        try:
            text = str(getattr(value, "value", value))
            if text:
                scope.set_tag(key, text[:TAG_LENGTH])
        except Exception:
            continue
    user = keys.get(correlation.USER_ID)
    if user:
        set_user = getattr(scope, "set_user", None)
        if set_user is not None:
            set_user({"id": str(user)})


def record_error(
    error: Exception,
    dto_name: str,
    layer: str,
    identity: ObservabilityIdentity,
    kind: ErrorKind = ErrorKind.INSTANCE,
    ignored_exceptions: IgnoredExceptions = (),
    details: Mapping[str, Any] | None = None,
    outcome: str = "",
    use_case: str = "",
    reported_exceptions: IgnoredExceptions = (),
) -> None:
    """Capture on the framework's own client, tagged with who and where — ``sincpro.use_case``
    is the use case's identity, ``dto_name`` when none is given.

    ``details`` (handler, DTO chain, where it failed, the execution's context) travel as
    the event's ``sincpro`` context; the handler is also a searchable tag.

    Context: besides the tags the alerts already read (``tenant``, ``sincpro.instance``,
    ``sincpro.dto``, the release), the event carries the keys the spans, the metrics and the
    logs share — ``service_name``, ``sincpro.version``, ``sincpro.context``,
    ``sincpro.use_case``, ``sincpro.outcome``, ``error.type`` — and the active span's
    ``trace_id``, as a tag and as the event's trace context, so an issue opens its trace.

    The host (Odoo) may capture the same exception object with its own release —
    that is a separate product event, and intentionally not suppressed here.

        record_error(KeyError("x"), "CreateInvoice", "feature", identity, outcome="internal")
            ->  one event: sincpro.kind="instance", sincpro.layer="feature",
                sincpro.dto="CreateInvoice", sincpro.outcome="internal", error.type="KeyError"
        record_error(ClientError("no stock"), "CreateInvoice", "feature", identity)
            ->  nothing: an answer, not a fault

    1. Without sentry-sdk installed, nothing is sent.
    2. An `instance` error that is not a fault (`is_fault`, with what the bus ignores and
       reports) is not sent; a `framework` one always is, under the framework's identity
       (`framework_identity`), the bus preserved.
    3. Nothing either when the SDK has no `isolation_scope`, or no client exists for the
       release (`setup.client_for` — no DSN).
    4. In an isolation scope bound to the framework's own client:
       4.1 `sincpro.kind`, `sincpro.layer`; `sincpro.dto`, `sincpro.instance` (the bus) and
           `sincpro.package` (the artifact) when known;
       4.2 `details` as the `sincpro` context, its `handler` also as `sincpro.handler`;
       4.3 the tags every signal shares and the trace (`_tag_correlation`), then the
           execution's keys and user (`_tag_execution`).
    Final: `capture_exception(error)`; anything that fails on the way is swallowed.
    """
    try:
        if not setup.SDK_AVAILABLE:
            return
        if kind == ErrorKind.INSTANCE and not is_fault(
            error, ignored_exceptions, reported_exceptions
        ):
            return
        if kind == ErrorKind.FRAMEWORK:
            identity = framework_identity(identity.bounded_context)

        import sentry_sdk

        isolation_scope = getattr(sentry_sdk, "isolation_scope", None)
        if isolation_scope is None:
            return
        client = setup.client_for(identity.release)
        if client is None:
            return

        with isolation_scope() as scope:
            set_client = getattr(scope, "set_client", None)
            if set_client is not None:
                set_client(client)
            scope.set_tag("sincpro.kind", kind)
            scope.set_tag("sincpro.layer", layer)
            if dto_name:
                scope.set_tag("sincpro.dto", dto_name)
            if identity.bounded_context:
                scope.set_tag("sincpro.instance", identity.bounded_context)
            if identity.artifact and identity.artifact != UNKNOWN:
                scope.set_tag("sincpro.package", identity.artifact)
            if details:
                scope.set_context("sincpro", dict(details))
                if details.get("handler"):
                    scope.set_tag("sincpro.handler", details["handler"])
            _tag_correlation(scope, error, use_case or dto_name, identity, outcome)
            _tag_execution(scope)
            sentry_sdk.capture_exception(error)
    except Exception:
        return


TAG_LENGTH = 200


"""What a Sentry tag holds; a longer value is cut there, never dropped."""
