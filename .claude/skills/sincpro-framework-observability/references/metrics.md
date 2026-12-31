# Metrics

The long form, in the framework repo: `docs/application_components/metrics.md`.

## By itself

Nothing to declare. Each run lands on `sincpro.use_case.duration` (seconds), labelled:

`service.name`, `sincpro.context`, `sincpro.use_case`, `sincpro.layer`, `sincpro.outcome`
(`ok` / the failure's kind), `sincpro.fault` (`true` / `false` — what an alert reads), `error.type`.

From that one metric a dashboard has rate (count), errors (outcome) and latency (buckets) of every
use case. A failure answered by an error handler is still recorded as its kind — the caller got an
answer, the use case did not succeed.

Framework pieces that count themselves: `sincpro.cache.outcomes`, `sincpro.idempotency.outcomes`,
`sincpro.queue.deliveries`, `sincpro.rate_limiter.refusals`.

## Declared: decorate

```python
from sincpro_framework.observability.metrics import metrics
from sincpro_framework.observability import field_path

@billing.feature(CommandIssueInvoice)
@metrics.counts(by=field_path(CommandIssueInvoice).currency)
@metrics.sums(field_path(ResponseIssueInvoice).total, by=field_path(CommandIssueInvoice).currency, unit="BOB")
@metrics.measures(field_path(ResponseIssueInvoice).lines, buckets=(1, 5, 10, 50))
class IssueInvoice(Feature): ...
```

| Decorator | Records on each **successful** run | Named |
|---|---|---|
| `@metrics.counts(by=)` | one more | `{bounded_context}.{use_case}.runs` |
| `@metrics.sums(field_path(X).field, by=, unit=)` | the field's value, added (a counter; a negative is dropped) | `{bounded_context}.{use_case}.{field}` |
| `@metrics.measures(field_path(X).field, by=, unit=, buckets=)` | the field's value, as a distribution | `{bounded_context}.{use_case}.{field}` |

`X` is the use case's Command, its Response, or its context type (`field_path(BillingContext)["channel"]`,
read off the execution context) — a path into any other DTO or context is refused at import. A
failed run is not counted here (it is in `sincpro.use_case.duration`, by kind).

**Labels are the project's choice.** One that is not an `Enum`, a `Literal` or a `bool` is accepted
with one warning where declared (`customer_id is str`): each distinct value is one more series.

**Every series also carries** `release`, `service.name`, `service.version` and the execution's
`tenant`, plus the context keys the bus names before the build
(`BoundedContext(..., metric_labels=["company"])` or `metric_labels:` in the settings).

## By hand, inside `execute`

```python
@pricing.feature(CommandPriceOrder)
class PriceOrder(Feature):
    lookups = metrics.counter(by=field_path(CommandPriceOrder).channel)   # pricing.price_order.lookups
    pricing = metrics.timer()
    discount = metrics.histogram(unit="BOB", buckets=(0, 10, 100))
    in_flight = metrics.up_down()

    def execute(self, dto: CommandPriceOrder) -> ResponsePriceOrder:
        self.in_flight.add(1)
        try:
            with self.pricing.time():          # seconds, with the block's outcome
                self.lookups.add(2, dto)        # labels read off the sources handed in
                self.discount.record(7)
            return ResponsePriceOrder(total=Decimal(93))
        finally:
            self.in_flight.add(-1)
```

| Instrument | Records | Call |
|---|---|---|
| `metrics.counter(by=, unit=)` | only up | `self.x.add(n, *sources)` |
| `metrics.up_down(by=, unit=)` | up and down | `self.x.add(±n, *sources)` |
| `metrics.histogram(by=, unit=, buckets=)` | a distribution | `self.x.record(value, *sources)` |
| `metrics.timer(by=, buckets=)` | seconds with `sincpro.outcome` | `with self.x.time(*sources):` |

`sources` are the objects `by=` references read from (the Command, the Response, a DTO built midway).

## Backend

| `OTEL_METRICS_EXPORTER` | Recorder |
|---|---|
| not set | OpenTelemetry when a meter provider/OTLP endpoint exists, else nothing |
| `otlp` | `OtelRecorder` (`[opentelemetry]`) |
| `prometheus` | `PrometheusRecorder`, scraped at `/metrics` (`[prometheus]`) |
| `none` / `OTEL_SDK_DISABLED=true` | nothing |

`SINCPRO_METRICS_BACKEND` (`auto`/`otel`/`prometheus`/`off`) set to anything but `auto` wins.
`metrics.use(recorder)` in code;
`metrics.using(recorder)` for a block (tests use `InMemoryRecorder`).
An instrument described outside a use case (the cache's outcomes, a queue's deliveries) is
measured with `metrics.emit(instrument, value, labels)`, through the same shield.
`metrics.declared_on(cls)` answers whether a use case declared a metric with a decorator.

Prometheus: names become `context_use_case_field`, a counter ends `_total`; `RestGateway.app()`
serves `/metrics` by itself when the process records to Prometheus. With several worker processes
set `PROMETHEUS_MULTIPROC_DIR` before start.

A backend of your own implements `Recorder` (`add`, `record`) — `from
sincpro_framework.observability.metrics import Recorder` — and proves itself with a test class that
inherits `RecorderContract` (`sincpro_framework.test_environment.unit`). `InMemoryRecorder` answers
`names()`, `totals(name)` and `observations(name)` for assertions. A recorder never has to guard
itself: every call is shielded, measuring never fails the use case it measures.
