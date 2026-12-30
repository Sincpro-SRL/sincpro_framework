# Execution outcome observations

Outcome listeners observe completion and unhandled failure at the documented scope. A handled failure can become an application response. Follow the [failure contract](failures.md) when deciding what the consumer of an outcome should interpret.

## Whose outcome did the listener observe?

A nested lookup can succeed before its enclosing command fails. Choose the operation whose completion matters to your metric. To count invoices actually posted, use a committed business fact with the required durability. To measure handler completions, observe the outcome at that handler.

Treat these signals as observations of running code. An outcome alone does not establish that a downstream service applied a fact or that a failed call made no changes.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### It goes with the exception

```python
import pytest

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.bus_pipeline.outcomes import ExecutionFailed
from sincpro_framework.bus_pipeline.outcomes.listeners import failure_listeners


class CommandIssueInvoice(DataTransferObject):
    order_id: str


class SiatUnavailable(Exception):
    pass


billing = UseFramework("billing-failures", log_after_execution=False)
heard: list[ExecutionFailed] = []


@billing.feature(CommandIssueInvoice)
class IssueInvoice(Feature):
    def execute(self, dto: CommandIssueInvoice) -> None:
        raise SiatUnavailable("SIAT is not answering")


@billing.on_failure                                   # every failure of this bus that escapes
def alert(failure: ExecutionFailed) -> None:
    heard.append(failure)


with billing.context({"tenant_id": "acme"}):
    with pytest.raises(SiatUnavailable) as raised:
        billing(CommandIssueInvoice(order_id="O-7"))

[failure] = heard
assert (failure.use_case, failure.error_type) == (
    "billing-failures.CommandIssueInvoice",
    "SiatUnavailable",
)
assert failure.dto == {"order_id": "O-7"} and failure.context["tenant_id"] == "acme"
assert (failure.kind, failure.retry_after) == ("internal", None)   # what every wire answers
assert raised.value.failure_id == failure.id          # the exception names the event
```

### What it says

```python
from sincpro_framework import exceptions


class CommandSendInvoice(DataTransferObject):
    invoice_id: str


class SiatDown(Exception):
    failure_kind = exceptions.FailureKind.UNAVAILABLE                # a later retry may succeed
    retry_after = 30                                      # seconds; one when it says nothing


siat = UseFramework("siat-failures", log_after_execution=False)
retries: list[ExecutionFailed] = []
siat.on_failure(retries.append)


@siat.feature(CommandSendInvoice)
class SendInvoice(Feature):
    def execute(self, dto: CommandSendInvoice) -> None:
        raise SiatDown("SIAT is down")


with pytest.raises(SiatDown):
    siat(CommandSendInvoice(invoice_id="F-1"))

assert (retries[0].kind, retries[0].retry_after) == ("unavailable", 30.0)
```

### Who hears it

```python
from sincpro_framework.event_driven import Publisher, Subscriber
from sincpro_framework.event_driven.adapters.sync_queue import SyncQueue

ops = UseFramework("ops-failures", log_after_execution=False)
incidents: list[ExecutionFailed] = []


@ops.feature(ExecutionFailed)                          # another bus, as any event
class OpenIncident(Feature):
    def execute(self, dto: ExecutionFailed) -> None:
        incidents.append(dto)


billing.publish_failures(to=Publisher(SyncQueue(Subscriber(ops))))
everything: list[ExecutionFailed] = []
failure_listeners.subscribe(everything.append)                  # every bus of the process

with pytest.raises(SiatUnavailable):
    billing(CommandIssueInvoice(order_id="O-8"))

assert incidents[0].dto == {"order_id": "O-8"} and len(everything) == 1
failure_listeners.clear()
```

### Every use case that answered

```python
from sincpro_framework.bus_pipeline.outcomes import ExecutionCompleted
from sincpro_framework.bus_pipeline.outcomes.listeners import completion_listeners


class CommandReserveStock(DataTransferObject):
    order_id: str


class ResponseReserveStock(DataTransferObject):
    reservation_id: str


warehouse = UseFramework("warehouse-outcomes", log_after_execution=False)
done: list[ExecutionCompleted] = []


@warehouse.feature(CommandReserveStock)
class ReserveStock(Feature):
    def execute(self, dto: CommandReserveStock) -> ResponseReserveStock:
        return ResponseReserveStock(reservation_id=f"R-{dto.order_id}")


@warehouse.on_completion                              # every use case of this bus that answered
def heard(completed: ExecutionCompleted) -> None:
    done.append(completed)


with warehouse.context({"tenant_id": "acme"}):
    warehouse(CommandReserveStock(order_id="O-7"))

[completed] = done
assert completed.use_case == "warehouse-outcomes.CommandReserveStock"
assert completed.dto == {"order_id": "O-7"}
assert completed.response == {"reservation_id": "R-O-7"}
assert completed.response_type == "ResponseReserveStock" and completed.context["tenant_id"] == "acme"
```

```python
audit = UseFramework("audit-outcomes", log_after_execution=False)
trail: list[str] = []


@audit.feature(ExecutionCompleted)                     # another bus, as any event
class RecordTrail(Feature):
    def execute(self, dto: ExecutionCompleted) -> None:
        trail.append(dto.use_case)


warehouse.publish_completions(to=Publisher(SyncQueue(Subscriber(audit))))
warehouse(CommandReserveStock(order_id="O-8"))

assert trail == ["warehouse-outcomes.CommandReserveStock"]   # audit's own run is not announced
completion_listeners.clear()
```

### Hearing less

```python
from sincpro_framework.ddd.criteria import Condition, Operator

large: list[str] = []
warehouse.on_completion(
    lambda completed: large.append(completed.dto["order_id"]),
    use_cases=[CommandReserveStock],
    when=[
        Condition(field="context.tenant_id", value="acme"),
        Condition(field="dto.order_id", operator=Operator.STARTS_WITH, value="O-1"),
    ],
)

with warehouse.context({"tenant_id": "acme"}):
    warehouse(CommandReserveStock(order_id="O-10"))
    warehouse(CommandReserveStock(order_id="O-20"))
warehouse(CommandReserveStock(order_id="O-11"))          # no tenant: not heard

assert large == ["O-10"]
```
