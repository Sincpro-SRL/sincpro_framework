# Execution metrics

Metrics record aggregate activity such as latency, counts, values and outcomes. Use a bounded set of labels. Request identifiers and user-specific context belong in traces or logs when the application's data policy permits them.

## Why a request ID makes a poor metric dimension

A counter grouped by operation can accumulate many requests into a small number of series. Grouping by a unique request ID creates a new series for almost every request and defeats aggregation. Keep individual execution identities in traces and choose bounded dimensions for comparisons over time.

Choose the provider, test what is emitted in the real deployment and keep the metric's meaning stable across use-case changes.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### The context

```python
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.observability.metrics import metrics
from sincpro_framework.observability.metrics.adapters.in_memory import InMemoryRecorder
from sincpro_framework.observability import field_path


class Currency(StrEnum):
    BOB = "BOB"
    USD = "USD"


class CommandIssueInvoice(DataTransferObject):
    customer_id: str
    currency: Currency
    total: Decimal
    channel: Literal["web", "pos"] = "web"


class ResponseIssueInvoice(DataTransferObject):
    number: str
    total: Decimal
    lines: int


billing = UseFramework("billing", log_after_execution=False)
```

### Measured by itself: every use case

```python
class CommandPing(DataTransferObject):
    pass


shop = UseFramework("shop", log_after_execution=False)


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

### Declared: decorate, and it counts, sums or measures

```python
@billing.feature(CommandIssueInvoice)
@metrics.counts(by=field_path(CommandIssueInvoice).currency)
@metrics.sums(field_path(ResponseIssueInvoice).total, by=field_path(CommandIssueInvoice).currency, unit="BOB")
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

# Every series also carries who and for whom — release, service, version, tenant — as known
# (correlation.md); here only the service is, and it is the bus.
service = ("service.name", "billing")
assert recorder.totals("billing.issue_invoice.runs") == {(("currency", "BOB"), service): 2}
assert recorder.totals("billing.issue_invoice.total") == {(("currency", "BOB"), service): 15.0}
```

### Labels: the project's choice, with one warning

```python
from structlog.testing import capture_logs

with capture_logs() as said:
    metrics.counts(by=field_path(CommandIssueInvoice).customer_id)

assert any("customer_id is str" in line["event"] for line in said)
```

### By hand, inside `execute`: named by its attribute

```python
class CommandPriceOrder(DataTransferObject):
    channel: Literal["web", "pos"]


class ResponsePriceOrder(DataTransferObject):
    total: Decimal


pricing = UseFramework("pricing", log_after_execution=False)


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
    pricing(CommandPriceOrder(channel="pos"), ResponsePriceOrder)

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

### Example: the tokens a model spends

```python
class CommandAsk(DataTransferObject):
    model: Literal["deepseek-chat", "claude-sonnet"]
    question: str


class ResponseAsk(DataTransferObject):
    answer: str
    input_tokens: int
    output_tokens: int


assistant = UseFramework("assistant", log_after_execution=False)


@assistant.feature(CommandAsk)
@metrics.sums(field_path(ResponseAsk).input_tokens, by=field_path(CommandAsk).model, unit="{token}")
@metrics.sums(field_path(ResponseAsk).output_tokens, by=field_path(CommandAsk).model, unit="{token}")
class Ask(Feature):
    def execute(self, dto: CommandAsk) -> ResponseAsk:
        return ResponseAsk(answer="…", input_tokens=120, output_tokens=40)


recorder = InMemoryRecorder()
with metrics.using(recorder):
    assistant(CommandAsk(model="deepseek-chat", question="¿saldo?"), ResponseAsk)

assert recorder.totals("assistant.ask.output_tokens") == {
    (("model", "deepseek-chat"), ("service.name", "assistant")): 40
}
```

### Prometheus — the reference stack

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
