# Measure a use case, and describe each run

A use case can say two more things of itself, beside its code. A **metric** is a number over many runs: how many
invoices, for how much, how long. An **attribute** is a value of one run, written on its trace: which customer, which
code the bank answered. Both are declared with a reference to a field, so renaming the field renames them.

What every use case already leaves without declaring anything is in [observability](observability.md).

## The problem: the chart that went empty and nobody noticed

The team has a chart of the sales by currency. It is fed by a line inside the use case, `count("sales", currency)`.
Somebody renames the field, corrects what fails, and the text `"currency"` of the chart is not code, so nothing fails.
The chart is empty for three weeks.

Then somebody adds the number of the invoice to the same counter, to find one that failed. The metrics system creates a
series for each invoice, and two days later it runs out of memory.

## The engineering concept

- **A metric has few values, and an attribute has all of them.** Each combination of labels is one more
  [series](https://prometheus.io/docs/practices/naming/) that is stored for ever. The currency has three values. The
  number of the invoice has as many as invoices: it goes on the
  [span](https://opentelemetry.io/docs/concepts/signals/traces/#attributes), which is one for each run.
- **Four signals tell how a service is**: how many calls, how many fail, how long they take, how full it is. Google calls
  them the [golden signals](https://sre.google/sre-book/monitoring-distributed-systems/). The first three are measured
  here for every use case. What the business wants to know is added to them.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| [The client of Prometheus](https://prometheus.github.io/client_python/) | A global counter, and a call in the code | Direct. The labels are texts, and the use case ends up full of lines that are not of the business |
| [OpenTelemetry](https://opentelemetry.io/docs/concepts/signals/metrics/) | Meters and spans, with any destination | A standard. The names, the labels and the keys are written by hand in each place |
| [Observations](https://docs.micrometer.io/micrometer/reference/observation.html) of Micrometer (Spring) | One observation gives a metric and a span, with keys of low and of high cardinality | The same idea of two places. They are texts, and chosen each time |
| Counting in the database | A query over the table of sales | Exact. It knows nothing of what failed or of how long it took |

## How Sincpro does it, and why

- **It is declared over the class.** `@metrics.sums(...)`, `@traces.attributes(...)`. `execute` stays with the business.
- **A field is code and not a text.** `field_path(CommandIssueInvoice).currency`. The editor completes it, a wrong name
  stops the program when it starts, and a rename reaches it.
- **The names come out by themselves.** `billing.issue_invoice.total`: the context, the use case and the field. Two teams
  do not choose two names for the same thing.
- **A label with too many values is said and not refused.** One that is not an enumeration or a yes or no leaves a warning
  when the program starts. The project decides.
- **Measuring never breaks a use case.** What fails while it is recorded is logged, and the sale goes on.
- **Only what ended well is added.** What failed is in the metric that every use case has, by kind.

```mermaid
flowchart LR
    Run["billing(CommandIssueInvoice)"] --> Always["What every run leaves<br/>duration, outcome, fault"]
    Run --> Declared["What it declares"]
    Declared --> Metric["Few values: currency, channel<br/>@metrics.counts, sums, measures"]
    Declared --> Attribute["Any value: customer, code of the bank<br/>@traces.attributes, traces.annotate"]
    Always --> Series[("Metrics: one series for each combination")]
    Metric --> Series
    Attribute --> Span[("Traces: one span for each run")]
```

## Executable example

### What every use case already measures

```python
from decimal import Decimal
from enum import StrEnum

from sincpro_framework import ApplicationService, DataTransferObject, Feature, BoundedContext
from sincpro_framework.observability import field_path, traces
from sincpro_framework.observability.metrics import metrics
from sincpro_framework.observability.metrics.adapters.in_memory import InMemoryRecorder


class CommandPing(DataTransferObject):
    pass


shop = BoundedContext("shop", log_after_execution=False)


@shop.feature(CommandPing)
class Ping(Feature):
    def execute(self, dto: CommandPing) -> None:
        return None


recorder = InMemoryRecorder()  # what a test records into; production uses a backend below
with metrics.using(recorder):
    shop(CommandPing())

((labels, durations),) = recorder.observations("sincpro.use_case.duration")
assert labels == {
    "service.name": "shop",  # the library or service; the bus stands in when none resolves
    "sincpro.context": "shop",
    "sincpro.use_case": "shop.CommandPing",
    "sincpro.layer": "feature",
    "sincpro.outcome": "ok",
    "sincpro.fault": "false",
    "error.type": "",
    "sincpro.run": "executed",  # or dry_run, or replayed
}
```

### Count, add up and measure what the business asks

```python
class Currency(StrEnum):
    BOB = "BOB"
    USD = "USD"


class Channel(StrEnum):
    WEB = "web"
    POINT_OF_SALE = "pos"


class CommandIssueInvoice(DataTransferObject):
    customer_id: str
    currency: Currency
    total: Decimal
    channel: Channel = Channel.WEB


class ResponseIssueInvoice(DataTransferObject):
    number: str
    total: Decimal
    lines: int


billing = BoundedContext("billing", log_after_execution=False)


@billing.feature(CommandIssueInvoice)
@metrics.counts(by=field_path(CommandIssueInvoice).currency)
@metrics.sums(field_path(ResponseIssueInvoice).total, by=field_path(CommandIssueInvoice).currency)
@metrics.measures(field_path(ResponseIssueInvoice).lines, buckets=(1, 5, 10, 50))
class IssueInvoice(Feature):
    """Issue an invoice."""

    def execute(self, dto: CommandIssueInvoice) -> ResponseIssueInvoice:
        return ResponseIssueInvoice(number="F-1", total=dto.total, lines=3)


recorder = InMemoryRecorder()
with metrics.using(recorder):
    for total in ("10", "5"):
        billing(
            CommandIssueInvoice(customer_id="c-1", currency=Currency.BOB, total=Decimal(total)),
            ResponseIssueInvoice,
        )

# Every series also says who and for whom, as far as it is known: release, service, version, tenant.
service = ("service.name", "billing")
assert recorder.totals("billing.issue_invoice.runs") == {(("currency", "BOB"), service): 2}
assert recorder.totals("billing.issue_invoice.total") == {(("currency", "BOB"), service): 15.0}
```

A label that has a value for each customer is accepted, and said:

```python
from structlog.testing import capture_logs

with capture_logs() as said:
    metrics.counts(by=field_path(CommandIssueInvoice).customer_id)

assert any("customer_id is str" in line["event"] for line in said)
```

### Describe each run on its trace

What the Command has is written before `execute`, so a run that fails has it too. What the Response has, when it
ends well:

```python
class Environment(StrEnum):
    PRODUCTION = "production"
    TEST = "test"


class CommandSendInvoice(DataTransferObject):
    tax_number: str
    branch_office: int
    environment: Environment
    document: bytes = b""


class ResponseSendInvoice(DataTransferObject):
    reception_code: str


tax = BoundedContext("tax-office", log_after_execution=False)


@tax.feature(CommandSendInvoice)
@traces.attributes(
    field_path(CommandSendInvoice).tax_number,  # tax.tax_number
    field_path(CommandSendInvoice).environment,  # tax.environment
    field_path(ResponseSendInvoice).reception_code,  # tax.reception_code
    namespace="tax",
    branch=field_path(CommandSendInvoice).branch_office,  # tax.branch: named, not derived
)
class SendInvoice(Feature):
    def execute(self, dto: CommandSendInvoice) -> ResponseSendInvoice:
        answered_by = "node-3"
        traces.annotate({"tax.answered_by": answered_by})  # known only here
        return ResponseSendInvoice(reception_code="R-77")


sent = tax(
    CommandSendInvoice(tax_number="1020304050", branch_office=0, environment=Environment.TEST),
    ResponseSendInvoice,
)
assert sent is not None and sent.reception_code == "R-77"
```

`traces.annotate` writes on the span of the use case that is running. In a Feature called by an ApplicationService it is
the one of the Feature. A value that a span cannot hold is left out, and said once:

```python
class CommandDeclareMonth(DataTransferObject):
    tax_number: str


@tax.app_service(CommandDeclareMonth)
@traces.attributes(field_path(CommandDeclareMonth).tax_number, namespace="tax")
class DeclareMonth(ApplicationService):
    def execute(self, dto: CommandDeclareMonth) -> None:
        self.feature_bus(
            CommandSendInvoice(
                tax_number=dto.tax_number, branch_office=0, environment=Environment.TEST
            ),
            ResponseSendInvoice,
        )
        traces.annotate({"tax.invoices": 1, "tax.raw": {"a": "document"}})  # the second is left out


tax(CommandDeclareMonth(tax_number="1020304050"))
```

### By hand, inside `execute`

What is not a field of the Command or of the Response is an attribute of the class, and gives its name to the metric:

```python
class CommandPriceOrder(DataTransferObject):
    channel: Channel


class ResponsePriceOrder(DataTransferObject):
    total: Decimal


pricing = BoundedContext("pricing", log_after_execution=False)


@pricing.feature(CommandPriceOrder)
class PriceOrder(Feature):
    lookups = metrics.counter(by=field_path(CommandPriceOrder).channel)
    pricing = metrics.timer()
    discount = metrics.histogram(unit="BOB", buckets=(0, 10, 100))
    in_flight = metrics.up_down()

    def execute(self, dto: CommandPriceOrder) -> ResponsePriceOrder:
        self.in_flight.add(1)
        try:
            with self.pricing.time():  # seconds, with the block's outcome
                self.lookups.add(2, dto)  # labels read off the sources handed in
                self.discount.record(7)
            return ResponsePriceOrder(total=Decimal(93))
        finally:
            self.in_flight.add(-1)


recorder = InMemoryRecorder()
with metrics.using(recorder):
    pricing(CommandPriceOrder(channel=Channel.POINT_OF_SALE), ResponsePriceOrder)

assert recorder.totals("pricing.price_order.lookups") == {
    (("channel", "pos"), ("service.name", "pricing")): 2
}
((timed, _),) = recorder.observations("pricing.price_order.pricing")
assert timed == {
    "sincpro.outcome": "ok",
    "sincpro.fault": "false",
    "error.type": "",
    "service.name": "pricing",
}
```

### The tokens that a model spends

```python
class Model(StrEnum):
    SMALL = "small"
    LARGE = "large"


class CommandAsk(DataTransferObject):
    model: Model
    question: str


class ResponseAsk(DataTransferObject):
    answer: str
    input_tokens: int
    output_tokens: int


assistant = BoundedContext("assistant", log_after_execution=False)


@assistant.feature(CommandAsk)
@metrics.sums(field_path(ResponseAsk).input_tokens, by=field_path(CommandAsk).model, unit="{token}")
@metrics.sums(field_path(ResponseAsk).output_tokens, by=field_path(CommandAsk).model, unit="{token}")
class Ask(Feature):
    def execute(self, dto: CommandAsk) -> ResponseAsk:
        return ResponseAsk(answer="…", input_tokens=120, output_tokens=40)


recorder = InMemoryRecorder()
with metrics.using(recorder):
    assistant(CommandAsk(model=Model.SMALL, question="How much do I owe?"), ResponseAsk)

assert recorder.totals("assistant.ask.output_tokens") == {
    (("model", "small"), ("service.name", "assistant")): 40
}
```

### In Prometheus

```python
from prometheus_client import CollectorRegistry

from sincpro_framework.observability.metrics.adapters.prometheus import PrometheusRecorder

scraped = PrometheusRecorder(CollectorRegistry())  # the default registry when none is given
with metrics.using(scraped):
    billing(
        CommandIssueInvoice(customer_id="c-1", currency=Currency.USD, total=Decimal(1)),
        ResponseIssueInvoice,
    )

page = scraped.exposition().decode()
assert (
    'billing_issue_invoice_runs_total{currency="USD",release="",service_name="billing",'
    'service_version="",tenant=""} 1.0'
) in page  # an unknown correlation label is empty: to Prometheus, absent
assert "sincpro_use_case_duration_seconds_bucket{" in page
```

### A backend of your own

```python
from sincpro_framework.observability.metrics import Recorder
from sincpro_framework.test_environment.unit import RecorderContract


class TestMyRecorder(RecorderContract):
    def make_recorder(self) -> Recorder:
        return InMemoryRecorder()  # yours

    def total(self, recorder, name, labels) -> float:
        return recorder.totals(name).get(tuple(sorted(labels.items())), 0)

    def count(self, recorder, name, labels) -> float:
        return sum(
            len(values) for found, values in recorder.observations(name) if found == labels
        )


TestMyRecorder().test_a_counter_adds_up_per_set_of_labels()  # pytest collects each one
```

## Reference

### Declared, over the class

| Decorator | What it records of each run that ended well | Its name |
|---|---|---|
| `@metrics.counts(by=...)` | One more | `context.use_case.runs` |
| `@metrics.sums(field_path(X).field, by=, unit=)` | The value of the field, added | `context.use_case.field` |
| `@metrics.measures(field_path(X).field, by=, unit=, buckets=)` | The value of the field, as a distribution | `context.use_case.field` |
| `@traces.attributes(field_path(X).field, ..., namespace="tax", name=field_path(X).other)` | The value, on the span | `namespace.field`, or `namespace.name` |

`X` is the Command of the use case, its Response, or the type of its [context](../core/context.md):
`field_path(BillingContext)["channel"]`. A field of anything else stops the program when it is imported. An amount of
[money](../core/money.md) is added up by its currency, one series for each.

### By hand, inside `execute`

| Attribute of the class | Is used | What it measures |
|---|---|---|
| `metrics.counter(by=, unit=)` | `self.x.add(1, dto)` | What only goes up |
| `metrics.up_down(by=, unit=)` | `self.x.add(-1, dto)` | What goes up and down |
| `metrics.histogram(by=, unit=, buckets=)` | `self.x.record(7, dto)` | A distribution |
| `metrics.timer(by=, buckets=)` | `with self.x.time(dto):` | Seconds, with how the block ended |
| none | `traces.annotate({"tax.code": code})` | A value on the span of the use case that is running |

### What the framework measures of itself

| Metric | Of what |
|---|---|
| `sincpro.use_case.duration` | Every use case: how many, how they ended and how long |
| `sincpro.cache.outcomes`, `sincpro.idempotency.outcomes` | The answers that were found, and the requests that were repeated |
| `sincpro.queue.deliveries` | Each message, and how it ended |
| `sincpro.rate_limiter.refusals` | The calls that did not pass |

### Where they go

| What the environment says | Who records |
|---|---|
| Nothing | OpenTelemetry, if there is a provider or an address (`OTEL_EXPORTER_OTLP_ENDPOINT`). If not, nobody |
| `OTEL_METRICS_EXPORTER=prometheus` | Prometheus, at `/metrics` of the [REST gateway](../entrypoints/rest.md) |
| `OTEL_METRICS_EXPORTER=otlp` | OpenTelemetry |
| `OTEL_METRICS_EXPORTER=none`, `OTEL_SDK_DISABLED=true` | Nobody |
| `SINCPRO_METRICS_BACKEND=auto`, `otel`, `prometheus` or `off` | If it is not `auto`, it wins over all of the above |
| `metrics.use(MyRecorder())`, `metrics.using(...)` in code | Yours, for the process or for a block |

## What it does not do

- **It does not say what a run did.** For one invoice, look at its trace or its log.
- **It does not count what failed.** The declared ones only add what ended well. What failed is in
  `sincpro.use_case.duration`, by `sincpro.outcome`.
- **It is not accounting.** A process that dies loses what it had not sent yet. A total that has to be exact is
  [asked to the database](analytics.md).
- **It hides nothing.** An attribute with an access token goes to whoever reads the traces. What is declared is a decision
  of the project.
- **It does not make charts or alerts.** They are made in the platform, with these names.

[Metrics](../../sincpro_framework/observability/metrics/) ·
[Attributes](../../sincpro_framework/observability/tracing/attributes.py) ·
[Tests](../../tests/observability/) · [Observability](observability.md)
