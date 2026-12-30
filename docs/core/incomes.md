# Execution start observations

An income listener observes a use case as execution begins. It is an integration point for operational observation. It should tolerate loss and avoid owning side effects that determine whether the operation is valid.

## What a start observation proves

A request can reach the bus and then be refused by an interceptor. Counting starts therefore answers how much work arrived. Pair starts with [outcomes](outcomes.md) to investigate completions. Counting starts alone as posted invoices would include requests that never reached the handler.

Use the [execution lifecycle](execution.md) to locate the signal relative to providers, interceptors and the handler. Use [events](../application_components/events.md) when the business needs a durable fact.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### A use case that begins

```python
from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.bus_pipeline.incomes import ExecutionStarted
from sincpro_framework.bus_pipeline.incomes.listeners import start_listeners
from sincpro_framework.bus_pipeline.outcomes import ExecutionCompleted


class CommandReserveStock(DataTransferObject):
    order_id: str


class ResponseReserveStock(DataTransferObject):
    reservation_id: str


warehouse = UseFramework("warehouse-incomes", log_after_execution=False)
began: list[ExecutionStarted] = []
ended: list[ExecutionCompleted] = []


@warehouse.feature(CommandReserveStock)
class ReserveStock(Feature):
    def execute(self, dto: CommandReserveStock) -> ResponseReserveStock:
        return ResponseReserveStock(reservation_id=f"R-{dto.order_id}")


@warehouse.on_start                                   # every use case of this bus that begins
def opened(started: ExecutionStarted) -> None:
    began.append(started)


warehouse.on_completion(ended.append)

with warehouse.context({"tenant_id": "acme"}):
    warehouse(CommandReserveStock(order_id="O-7"))

[started] = began
assert started.use_case == "warehouse-incomes.CommandReserveStock"
assert started.dto == {"order_id": "O-7"}
assert started.context["tenant_id"] == "acme"
assert started.execution_id == ended[0].execution_id    # the outcome of the same execution
```

### Where it stands: before the interceptors

```python
from typing import Any

shop = UseFramework("shop-incomes", log_after_execution=False)
handled: list[str] = []
opened_with: list[ExecutionStarted] = []


@shop.feature(CommandReserveStock)
class Reserve(Feature):
    def execute(self, dto: CommandReserveStock) -> None:
        handled.append(dto.order_id)


@shop.interceptor(CommandReserveStock)
def adjust(dto: CommandReserveStock, call_next: Any) -> Any:
    return call_next(dto.model_copy(update={"order_id": "ADJUSTED"}))


shop.on_start(opened_with.append)
shop(CommandReserveStock(order_id="O-7"))

assert opened_with[0].dto == {"order_id": "O-7"}        # as it was handed
assert handled == ["ADJUSTED"]                          # as the handler received it
```

### Who hears it

```python
from sincpro_framework.event_driven import Publisher, Subscriber
from sincpro_framework.event_driven.adapters.sync_queue import SyncQueue

ops = UseFramework("ops-incomes", log_after_execution=False)
trail: list[str] = []


@ops.feature(ExecutionStarted)                         # another bus, as any event
class RecordTrail(Feature):
    def execute(self, dto: ExecutionStarted) -> None:
        trail.append(dto.use_case)


warehouse.publish_starts(to=Publisher(SyncQueue(Subscriber(ops))))
everything: list[ExecutionStarted] = []
start_listeners.subscribe(everything.append)                    # every bus of the process

warehouse(CommandReserveStock(order_id="O-8"))

assert trail == ["warehouse-incomes.CommandReserveStock"]   # ops' own run is not announced
assert len(everything) == 1
start_listeners.clear()
```
