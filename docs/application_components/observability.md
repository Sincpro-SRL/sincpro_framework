# Observability

Every bus instruments itself. Each use case run leaves a span, a duration metric, log lines and,
when it fails, one error report, all from the same context. Installing an extra and setting an
environment variable only decides where those signals go. This page explains what is emitted, how
one failure is judged the same on every signal, and how an operator moves from a symptom to the
execution that caused it.

## The problem: four tools, four stories

A customer says invoices fail for tenant `acme` since this morning's release. The operator opens
four tools.

Prometheus shows a higher error rate, but its series carry no tenant, so every customer looks
equally affected. Tempo has spans for the HTTP requests but none for the use cases inside them.
Loki has the failing log lines, without a trace id to jump from. GlitchTip shows 4,000 new issues:
3,990 are `InvoiceNotFound` answers to a client that polls with stale ids, and the ten crashes
that matter are buried under them. GlitchTip names the release `billing-2.4.0`, Tempo's
`service.name` is `billing:2.4.0:sales`, and Prometheus has no version at all, so nobody can
say whether the release caused it.

None of the tools is wrong. They disagree because each signal was instrumented separately,
named its service differently, and decided on its own what counts as an error.

## The engineering concept

Logs, metrics and traces are the three pillars of observability (Cindy Sridharan,
*Distributed Systems Observability*, O'Reilly 2018), with error tracking as their usual fourth
companion. The pillars are only useful together when they share identifiers.
[OpenTelemetry](https://opentelemetry.io/docs/concepts/signals/) gives them a common model:
**resource attributes** say who emits (`service.name`, `service.version`), and the
[semantic conventions](https://opentelemetry.io/docs/specs/semconv/) fix the names of the rest
(`error.type`). [W3C Trace Context](https://www.w3.org/TR/trace-context/) carries the trace across
process boundaries as a `traceparent` header.

The conventions also settle what an error is. For an HTTP server span, OpenTelemetry leaves the
status unset on a 4xx and sets it to error only on a 5xx
([semantic conventions for HTTP spans](https://opentelemetry.io/docs/specs/semconv/http/http-spans/)): a
client's bad request is an answer, not a failure of the server. Google's SRE book makes the same
cut for alerting in [Monitoring Distributed Systems](https://sre.google/sre-book/monitoring-distributed-systems/):
page on symptoms of the service, not on traffic that the service answered correctly.

Error trackers group failures by release: [Sentry releases](https://docs.sentry.io/product/releases/)
(and [GlitchTip](https://glitchtip.com/), which speaks Sentry's protocol) need the exact artifact
version to say "this started in 2.4.0".

## How the industry solves it, and the alternatives

| Approach | What it gives | What stays open |
|---|---|---|
| OpenTelemetry zero-code instrumentation | Spans for HTTP, database and client calls without code | Spans name routes and SQL, not use cases; no tenant or business keys unless the application adds them |
| Sentry SDK alone | Exceptions with stack traces, grouped by release | Every unhandled exception is an issue, including expected refusals, unless the project filters them one by one |
| Commercial APM agents (Datadog, New Relic) | All signals in one vendor, correlated by the agent | Vendor lock-in; the domain's notion of "expected failure" is still the project's to encode |
| Logging with MDC (Spring + Micrometer Tracing, structlog contextvars) | Trace ids and request keys on every log line | Metrics and error reports read their labels elsewhere, so the keys drift between signals |

## How Sincpro does it, where it differs, and why

**The bus instruments itself; extras choose destinations.** A use case run opens a span named
`context/DTO`, records `sincpro.use_case.duration`, binds its coordinates to every log line and,
on a fault, sends one event to GlitchTip. Without `[opentelemetry]` or `[sentry]`, or without an
endpoint or DSN, those backends are no-ops and the log lines keep every key. A measurement or a
report never fails a use case.

**Two doors.** `Observability` belongs to one `BoundedContext`: it knows which one it is, installs
its own `TracerProvider` and an isolated Sentry client, and never replaces a provider or
client that a host (Odoo, FastAPI, Celery) already installed. `process` belongs to the transport
around the buses: the ASGI request, the httpx call, uvicorn's loggers, a 500 that dies before any
Feature runs. Those signals carry the process identity, never a bus's name. `http_middleware(app)`
and `configure_process_logging(level)` wire that door for an HTTP host in two lines.

**One identity for every signal.** `APP_RELEASE` is the Sincpro standard on deployed services, for
example `registry.example.com/sales/sincpro-billing:2.4.0`. It is the GlitchTip release verbatim;
`service.name` is the artifact without registry or tag (`sincpro-billing`) and `service.version`
is the tag (`2.4.0`). The same three values go on log lines, span resources, metric series and
GlitchTip events. A library that builds a bus inside a host (an SDK inside Odoo) keeps its own
distribution name and version, so a host's `APP_RELEASE` never relabels it.

**The execution context is on every signal.** The entrance, `billing.context(...)`, an interceptor, a
hook and `self.context` all write to one context, and every signal reads it when it is recorded:
a key set midway is on the span, the metric and the GlitchTip event that close the execution.
`release`, `service.name`, `service.version` and `tenant` go on every metric series; the tenant is
the execution's, else the authenticated identity's, else the deployment's (`TENANT`). Other context
keys go on log lines, spans and GlitchTip tags as they are; on metrics, only the keys declared in
`metric_labels`, because a backend fixes a series' labels when it creates the instrument. The only
filter is the one the project sets: `hide_in_logs` keeps a key off all four signals.

**One judgement for every signal.** `is_fault` decides once whether a failure is a problem of the
service or an answer the caller was meant to get. A `ClientError` or a `DomainError` is an answer:
an `info` log line without a traceback, no GlitchTip event, a span that is not in error,
`sincpro.fault="false"` on the metric and `fault=False` on `ExecutionFailed`. Anything else (a
crash, a `ProgrammingError`, an `ExternalServiceError`) is a fault: an `error` line with its
traceback, one GlitchTip event, a span in error, `sincpro.fault="true"`. `sincpro.outcome` keeps
the failure's kind either way (`ok`, `domain`, `not_found`, `unavailable`, `internal`, ...), so a
dashboard still shows refusals. `ignore_sentry_exceptions` and `report_sentry_exceptions` move a
class across the line for one bus, and every signal follows.

**Reported once.** The handler that raised describes the failure on its span and sends it to
GlitchTip. Outer layers the same error crosses only set their span's outcome. The outermost call
writes the one log line. A transport that catches what a bus raised asks
`process.was_reported(error)` before logging it again.

**A remote call is observed on both sides.** A call forwarded to another service opens a span with
`sincpro.layer="remote"` on the caller, parent of the host's span, judged by the same rule
([remote contexts](../entrypoints/remote-contexts.md)).

## One execution, four signals

```mermaid
flowchart LR
    X["billing(CommandPostPayment)<br/>context: tenant, user, keys"] --> S["span billing/CommandPostPayment<br/>sincpro.use_case, sincpro.layer,<br/>tenant, context keys"]
    X --> M["sincpro.use_case.duration<br/>release, service.name, service.version,<br/>tenant, sincpro.outcome, sincpro.fault"]
    X --> L["log lines<br/>trace_id, span_id, execution_id,<br/>correlation_id, context keys"]
    X --> J{is_fault?}
    J -- "yes" --> G["one GlitchTip event<br/>release, tags, trace_id"]
    J -- "yes" --> E["error line with traceback,<br/>span status ERROR"]
    J -- "no" --> I["info line, no event,<br/>span not in error"]
    S --> T[(Tempo / OTLP)]
    M --> P[(Prometheus or OTLP)]
    L --> O[(stdout or file, shipped by the collector)]
```

## Executable example: one failure, judged the same everywhere

The example records metrics into an `InMemoryRecorder` and captures log lines in memory. The
same code exports to OTLP, Prometheus and GlitchTip once the deployment sets their variables.

### The context

```python
import pytest
from structlog.testing import capture_logs

from sincpro_framework import DataTransferObject, Feature, BoundedContext
from sincpro_framework.bus_pipeline.outcomes import ExecutionFailed
from sincpro_framework.ddd.exceptions import DomainError
from sincpro_framework.observability import ObservabilityIdentity, process
from sincpro_framework.observability.metrics import metrics
from sincpro_framework.observability.metrics.adapters.in_memory import InMemoryRecorder


class CommandPostPayment(DataTransferObject):
    invoice_id: str
    amount: int


class ResponsePostPayment(DataTransferObject):
    receipt: str


class OverpaidInvoice(DomainError):
    pass


class BankLinkDown(Exception):
    pass


billing = BoundedContext("billing-observed", log_after_execution=False)


@billing.feature(CommandPostPayment)
class PostPayment(Feature):
    def execute(self, dto: CommandPostPayment) -> ResponsePostPayment:
        billing.logger.info("posting payment", invoice_id=dto.invoice_id)
        if dto.amount > 500:
            raise OverpaidInvoice(f"{dto.invoice_id} is paid beyond its balance")
        if dto.amount < 0:
            raise BankLinkDown("the bank's link did not answer")
        return ResponsePostPayment(receipt=f"RC-{dto.invoice_id}")


failures: list[ExecutionFailed] = []
billing.on_failure(failures.append)
recorder = InMemoryRecorder()
```

### The context of the execution is on the log line and the metric

```python
with metrics.using(recorder), capture_logs() as lines:
    with billing.context({"tenant_id": "acme", "company": "acme-srl", "correlation_id": "req-41"}):
        billing(CommandPostPayment(invoice_id="F-1", amount=200))

[posting] = [line for line in lines if line["event"] == "posting payment"]
assert posting["tenant"] == "acme" and posting["company"] == "acme-srl"
assert posting["correlation_id"] == "req-41" and posting["execution_id"]
assert posting["sincpro_use_case"] == "billing-observed.CommandPostPayment"

[(labels, _)] = recorder.observations("sincpro.use_case.duration")
assert labels["tenant"] == "acme" and labels["sincpro.outcome"] == "ok"
```

### A refusal is an answer; a crash is a fault

```python
recorder.clear()
with metrics.using(recorder), capture_logs() as lines:
    with billing.context({"tenant_id": "acme"}):
        with pytest.raises(OverpaidInvoice):
            billing(CommandPostPayment(invoice_id="F-2", amount=900))
        with pytest.raises(BankLinkDown) as crashed:
            billing(CommandPostPayment(invoice_id="F-3", amount=-1))

said = {line["error_type"]: line for line in lines if "error_type" in line}
assert said["OverpaidInvoice"]["log_level"] == "info"
assert said["OverpaidInvoice"]["sincpro_fault"] == "false"
assert said["BankLinkDown"]["log_level"] == "error"
assert said["BankLinkDown"]["sincpro_fault"] == "true"

judged = {
    labels["error.type"]: (labels["sincpro.outcome"], labels["sincpro.fault"])
    for labels, _ in recorder.observations("sincpro.use_case.duration")
}
assert judged == {"OverpaidInvoice": ("domain", "false"), "BankLinkDown": ("internal", "true")}
assert [(one.error_type, one.fault) for one in failures] == [
    ("OverpaidInvoice", False),
    ("BankLinkDown", True),
]

assert process.was_reported(crashed.value)         # a transport does not log it a second time
```

### The project moves the line, and every signal follows

```python
billing.ignore_sentry_exceptions(BankLinkDown)     # an outage the team tracks elsewhere
billing.report_sentry_exceptions(OverpaidInvoice)  # a refusal the team wants to see
assert billing.observability.faulted(BankLinkDown("down")) is False
assert billing.observability.faulted(OverpaidInvoice("over")) is True
```

### One release, read the same way by every backend

```python
identity = ObservabilityIdentity(artifact="registry.example.com/sales/sincpro-billing:2.4.0")
assert identity.service_name == "sincpro-billing"
assert identity.service_version == "2.4.0"
assert identity.release == "registry.example.com/sales/sincpro-billing:2.4.0"
```

## Follow a symptom to an execution

| Question | Where to look | Key |
|---|---|---|
| A bump or a bug? | Error rate of `sincpro.use_case.duration` by `service.version` | `sincpro.fault="true"` |
| One customer or all? | The same series by `tenant` | `tenant` |
| Which use case? | By `sincpro.use_case` | `sincpro.use_case` |
| Our code or a dependency? | `sincpro.outcome` | `unavailable` is a dependency, `domain` a business rule, `internal` a bug |
| What happened in this request? | Tempo, from the metric's exemplar or the log line | `trace_id` |
| Every step of this order's flow? | Loki or the span attributes | `correlation_id`, then `causation_id` for the tree |
| Which crash, which line? | GlitchTip, filtered by release and tenant | `release`, `tenant`, `trace_id` tag |

## Reference

### Where each signal goes

| Signal | Extra | Destination |
|---|---|---|
| Log lines with `trace_id`, `span_id` and the context | none | stdout, or the file `SINCPRO_FRAMEWORK_LOG_FILE_PATH` names |
| Traces: a span per use case | `[opentelemetry]` | `OTEL_EXPORTER_OTLP_ENDPOINT` (Tempo, Jaeger, any OTLP collector) |
| Errors: each fault once | `[sentry]` | `SENTRY_PYTHON_DSN` (GlitchTip, Sentry) |
| Metrics: every use case, plus what it declares | `[prometheus]` or `[opentelemetry]` | `/metrics`, or OTLP (see [metrics](metrics.md)) |

### Environment

| Variable | Effect |
|---|---|
| `APP_RELEASE` | The deployed artifact with its version; the GlitchTip release verbatim, source of `service.name` and `service.version` |
| `OTEL_SERVICE_NAME` | Names the deployment when `APP_RELEASE` is absent |
| `TENANT` | The deployment's tenant; also read from `tenant` in `OTEL_RESOURCE_ATTRIBUTES`. GlitchTip `environment` |
| `OTEL_RESOURCE_ATTRIBUTES` | What the deployment declares wins over what the framework derives |
| `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_HEADERS`, `OTEL_EXPORTER_OTLP_PROTOCOL` | Where and how spans (and OTLP metrics) are exported |
| `OTEL_TRACES_SAMPLER_ARG` | Ratio for traces this bus starts; an upstream decision always wins (`ParentBased`) |
| `OTEL_TRACES_EXPORTER`, `OTEL_METRICS_EXPORTER`, `OTEL_SDK_DISABLED` | OpenTelemetry's own switches, honoured |
| `SENTRY_PYTHON_DSN` | The GlitchTip or Sentry project |
| `SINCPRO_METRICS_BACKEND` | `auto`, `prometheus`, `otel` or `off` |

### Per bus

| API | Effect |
|---|---|
| `BoundedContext(name, package="", hide_in_logs=(), metric_labels=())` | `package` names the distribution for the release; `hide_in_logs` keeps context keys off every signal; `metric_labels` puts context keys on every metric series |
| `billing.ignore_sentry_exceptions(*types)` | These classes are not faults on this bus |
| `billing.report_sentry_exceptions(*types)` | These classes are faults on this bus, even a `ClientError` or `DomainError` |
| `bus.observability.faulted(error)` | The judgement every signal reads |
| `bus.observability.status` | `ObservabilityStatus(sentry=..., otel=...)`, each a `ComponentStatus` with `state` (`on`, `off`, `failed`) and `reason` |
| `billing.with_trace(trace_id=None, span_id=None, carrier=None)` | Opens a trace around a block; the parent is the carrier's `traceparent`, else the ids, else a new root |
| `billing.with_parent_trace()` | Adopts the active OpenTelemetry span for log correlation |
| `traces.attributes(...)`, `traces.annotate({...})` | What a use case adds to its own span ([metrics and attributes](metrics.md#describe-each-run-on-its-trace)) |

### The process door

| API | Effect |
|---|---|
| `process.identity` | `ObservabilityIdentity` of the process, without a bus |
| `process.status` | Who owns the global tracer provider: `on:installed`, `on:host`, `off:*` |
| `process.tracer(name)` | A tracer for a transport span; `None` without OpenTelemetry |
| `process.current_span()`, `process.span_failed(span, error)` | The running span; mark a span the transport opened as failed |
| `process.bind_logger(logger)` | A process logger stamps `trace_id` and `span_id` |
| `process.was_reported(error)` | Whether a bus already logged this error |
| `process.record_error(error, layer="process")` | Reports a transport failure under the process release |
| `http_middleware(app, quiet_paths, trust_incoming_trace, describe, body_bytes)` | One JSON access line and one server span per request (`sincpro_framework.observability.http`) |
| `configure_process_logging(level)` | uvicorn, httpx and Starlette log in the framework's format, with trace ids; one with no handlers and no propagation (`uvicorn --no-access-log`) is left as it is |
| `trace_carrier()`, `within_trace(carrier)` | Write the running trace as W3C headers; run a block inside the trace they name |

### Keys on each signal

| Concept | Log field | Span | Metric label | GlitchTip |
|---|---|---|---|---|
| release | `release` | resource `release` | `release` | the release, and tag `release` |
| service | `service_name` | resource `service.name` | `service.name` | tag `service_name` |
| version | `service_version` | resource `service.version` | `service.version` | tag `service_version` |
| tenant | `tenant` | `tenant` | `tenant` | tag `tenant` |
| bounded context | `sincpro_context` | `sincpro.context`, span name `context/DTO` | `sincpro.context` | tags `sincpro.context`, `sincpro.instance` |
| use case | `sincpro_use_case` | `sincpro.use_case` | `sincpro.use_case` | tags `sincpro.use_case`, `sincpro.dto` |
| layer | `sincpro_layer` | `sincpro.layer` (`feature`, `application_service`, `remote`) | `sincpro.layer` | tag `sincpro.layer` |
| outcome, fault | `sincpro_outcome`, `sincpro_fault` (failure line) | `sincpro.outcome`, `sincpro.fault` | `sincpro.outcome`, `sincpro.fault` | tag `sincpro.outcome`; only faults are sent |
| error | `error_type` | `error.type` | `error.type` | the exception, and tag `error.type` |
| execution identity | `execution_id`, `causation_id`, `correlation_id` | span attributes of the same name | not a label | tags of the same name |
| trace | `trace_id`, `span_id` | the span | exemplar | tag `trace_id` |

## What it does not do, and known limits

- **Logs are not exported over OTLP.** They are JSON lines on stdout or in a file; the platform's
  collector ships them.
- **Metric labels are fixed at build.** A context key becomes a label only when it is in
  `metric_labels` before the bus is built. Unique values (an order id) belong on spans and log
  lines, where they do not create a series each.
- **The framework filters nothing by content.** Every context key reaches every signal except
  those named in `hide_in_logs`. What goes into the context is the project's decision.
- **No sampling policy of its own.** A bus that starts a trace applies `OTEL_TRACES_SAMPLER_ARG`;
  everything else follows the upstream decision.
- **No dashboards or alerts.** The keys are designed for them; the dashboards and alert rules
  belong to the platform.

[Measure a use case](metrics.md) · [Execution signals](../core/signals.md) ·
[Implementation](../../sincpro_framework/observability/) ·
[Correlation rule](../../sincpro_framework/observability/correlation.py) ·
[Fault judgement](../../sincpro_framework/common/failures/classification.py) ·
[Correlation contract tests](../../tests/observability/test_correlation_contract.py) ·
[One judgement, every signal](../../tests/observability/test_one_judgement_every_signal.py) ·
[Execution correlation tests](../../tests/observability/test_execution_correlation.py) ·
[HTTP host tests](../../tests/observability/test_http_host.py)
