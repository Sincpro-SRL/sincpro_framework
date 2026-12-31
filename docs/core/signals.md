# Execution signals and domain events

A running service says two different things. "The use case `CapturePayment` ran and answered in
40 ms" is a fact about the **execution**. "Payment P-7 was captured for order O-1" is a fact about
the **business**. Sincpro gives each its own mechanism: execution signals (`ExecutionStarted`,
`ExecutionCompleted`, `ExecutionFailed`) and domain events. This page explains why they are
different, how each one behaves, and which one a given job needs.

## The problem: a payment that completed and never happened

An order service runs `PayOrder`, an ApplicationService. Inside one unit of work it runs the
`CapturePayment` Feature, which records a `PaymentCaptured` fact and saves the payment. Then it
checks stock one last time. The last unit was sold a second ago, so `PayOrder` raises and the
unit of work rolls back. No payment row exists.

Two teams were listening.

The operations team counts handler completions to build its latency and throughput dashboards.
For them `CapturePayment` really did run and really did answer; the parent's rollback does not
change how long the handler took.

The invoicing team issues an invoice whenever a payment is captured. If they had listened to
"`CapturePayment` completed", they would now invoice a payment that the database never kept. They
need the fact that survived the commit, delivered after the commit, and delivered again if the
broker was down at that moment.

One event stream cannot serve both. An observation of running code must be immediate, cheap and
allowed to be lost. A business fact must be durable, tied to the transaction and delivered at
least once.

## The engineering concept

Execution signals are **instrumentation events**: the runtime announces what it is doing, in
process, to whoever subscribed. Rails' [`ActiveSupport::Notifications`](https://guides.rubyonrails.org/active_support_instrumentation.html),
.NET's `DiagnosticSource` and the request signals of Django are the same idea. They are the raw
material of logs, metrics and audits of "who called what".

Domain events are part of the model. Martin Fowler's [Domain Event](https://martinfowler.com/eaaDev/DomainEvent.html)
and Vaughn Vernon's *Implementing Domain-Driven Design* describe them as facts the domain
experts care about, named in the ubiquitous language, recorded by the aggregate that changed.
Fowler's [What do you mean by "Event-Driven"?](https://martinfowler.com/articles/201701-event-driven.html)
separates event notification from event-carried state transfer and event sourcing; all three are
about domain facts. Delivering a domain fact reliably to another process needs the
[Transactional Outbox](https://microservices.io/patterns/data/transactional-outbox.html): the
event is stored in the same transaction as the change, and published only after commit.

## How the industry solves it, and the alternatives

| Mechanism | What it is | The trap |
|---|---|---|
| [Django signals](https://docs.djangoproject.com/en/stable/topics/signals/) (`post_save`) | In-process callbacks fired by the ORM | `post_save` fires inside the transaction, before commit. A receiver that calls another service acts on data that may roll back; Django's answer is [`transaction.on_commit`](https://docs.djangoproject.com/en/stable/topics/db/transactions/#performing-actions-after-commit), which still loses the action if the process dies after commit |
| Spring `ApplicationEventPublisher` | In-process events; `@TransactionalEventListener(phase = AFTER_COMMIT)` defers a listener to the commit | Synchronous and in memory: after-commit listeners are not durable, so a crash between commit and listener loses the fact |
| MediatR `INotification` | In-process publish to every handler | Mixes instrumentation and domain facts in one mechanism; no transaction awareness |
| Rails `ActiveSupport::Notifications` | Instrumentation of the runtime | Built for measurements, never for business facts, which is the right split |
| Outbox (Debezium, NServiceBus, Sincpro's `PublishOnCommit`) | The event is a row written with the change; a relay publishes it after commit | Durable and tied to the transaction; consumers deduplicate by event id |

## How Sincpro does it, where it differs, and why

**Two mechanisms, one vocabulary.** Execution signals are `DomainEvent` subclasses, so a bus, a
queue or a broker receives them like any event (`publish_completions(to=Publisher(...))`). Their
names say what they are: `sincpro.execution.v1.started`, `sincpro.execution.v1.completed`,
`sincpro.execution.v1.failed`. They are facts about an execution, announced to listeners and
written nowhere.

**Execution signals observe; they never control.** A listener runs in the thread of the
execution, in the order it was added. A listener that raises is logged; the execution and the
other listeners go on. The execution takes no result from a listener and does not know whether
one ran. Nothing is retried or stored. This is the contract an instrumentation
hook needs: an audit listener with a bug never fails a checkout.

**Nothing is built when nobody listens.** A bus without listeners builds no event; the cost of a
signal is paid only by the project that asked for it.

**Where each one stands on the path.** `ExecutionStarted` is announced before the interceptors,
so it carries the DTO as the caller handed it. `ExecutionCompleted` is announced for every
Feature and ApplicationService that answered, nested Features included. `ExecutionFailed` is
announced once, where the caller receives the exception: it names the innermost use case that
raised, the bus the failure escaped from, its `kind` (what every wire answers), its `fault`
(problem of the service, or an answer for the caller) and the `retry_after` it declared. The
escaped exception carries the event's id as `failure_id`, so a log line, a REST problem and the
event point at the same failure.

**Listen to less, not to everything.** Every way to listen takes `use_cases=[...]` and
`when=...`, a filter of [criteria](persistence/criteria.md) over the event's fields by path:
`context.tenant_id`, `dto.amount`, `kind`, `fault`. A pager hears only
`when=Condition(field="fault", value=True)`.

**A bus, or the whole process.** `payments.on_completion(listener)` hears one bounded context.
`completion_listeners.subscribe(listener)` hears every bus of the process; `start_listeners` and
`failure_listeners` do the same for the other two. A listener of the process is registered where
no bus shows it, which is why the [service map](../entrypoints/remote-contexts.md#configure-the-move)
lists them.

**Hearing a signal is not announced.** A bus whose use case handles an `ExecutionCompleted` does
not announce that execution, so publishing completions to an audit bus never loops.

**Domain events take the execution's chain.** An event recorded inside an execution gets
`causation_id` = that execution's id and `correlation_id` = its flow, unless it already carries
them. The invoice issued from `PaymentCaptured` is therefore linked to the `CapturePayment`
execution and to the whole order flow, with no code in the handler.

**Domain events wait for the commit.** An aggregate records the fact; the repository stores it
in the bounded context's event table with the change, and `PublishOnCommit` hands it to the
publisher after the transaction succeeds. A rollback removes the change and the fact together.
`PublishOnCommit.redeliver(...)` re-sends what a down broker missed. See
[domain events and delivery](../application_components/events.md).

## Two listeners, one rollback

```mermaid
sequenceDiagram
    participant P as PayOrder (ApplicationService)
    participant C as CapturePayment (Feature)
    participant U as Unit of work
    participant L as on_completion listener
    participant B as Publisher (broker)
    P->>U: open the unit
    P->>C: feature_bus(CommandCapturePayment)
    C->>U: save Payment with PaymentCaptured recorded
    C-->>P: ResponseCapturePayment
    Note over C,L: ExecutionCompleted for CapturePayment, at once
    C-)L: ExecutionCompleted
    alt stock still available
        P->>U: leave the block: commit
        U-)B: PaymentCaptured, after the commit
        Note over P,L: ExecutionCompleted for PayOrder
    else the last unit was sold
        P->>U: StockGone leaves the block: rollback
        Note over U,B: no payment row, no PaymentCaptured
        Note over P,L: ExecutionFailed once, naming PayOrder
    end
```

## Executable example: what each listener sees

### The context

```python
from dataclasses import dataclass

import pytest

from sincpro_framework import ApplicationService, DataTransferObject, Feature, BoundedContext
from sincpro_framework.bus_pipeline.incomes import ExecutionStarted
from sincpro_framework.bus_pipeline.outcomes import ExecutionCompleted, ExecutionFailed
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import DeliverableEventMixin, DomainEvent, Entity
from sincpro_framework.ddd.criteria import Condition
from sincpro_framework.ddd.exceptions import DomainError


@dataclass(kw_only=True)
class PaymentCaptured(DeliverableEventMixin, DomainEvent):
    name = "payments.payment.v1.captured"

    order_id: str = ""
    amount: int = 0


@dataclass
class Payment(Entity):
    order_id: str = ""
    amount: int = 0

    def capture(self) -> None:
        self.record(PaymentCaptured(order_id=self.order_id, amount=self.amount))


class Broker:
    def __init__(self) -> None:
        self.sent: list[DomainEvent] = []

    def publish(self, event: DomainEvent) -> None:
        self.sent.append(event)


class CommandCapturePayment(DataTransferObject):
    order_id: str
    amount: int


class ResponseCapturePayment(DataTransferObject):
    payment_id: str


class CommandPayOrder(DataTransferObject):
    order_id: str
    amount: int


class ResponsePayOrder(DataTransferObject):
    payment_id: str


class StockGone(DomainError):
    pass


broker = Broker()
repository = MemoryRepository(publish_on_commit=broker)
payments = BoundedContext("payments", log_after_execution=False)
payments.add_dependency("repository", repository)


@payments.feature(CommandCapturePayment)
class CapturePayment(Feature):
    repository: MemoryRepository

    def execute(self, dto: CommandCapturePayment) -> ResponseCapturePayment:
        payment = Payment(order_id=dto.order_id, amount=dto.amount)
        payment.capture()
        self.repository.save(payment)                      # joins the unit of PayOrder
        return ResponseCapturePayment(payment_id=payment.id)


@payments.app_service(CommandPayOrder)
class PayOrder(ApplicationService):
    repository: MemoryRepository

    def execute(self, dto: CommandPayOrder) -> ResponsePayOrder:
        with self.repository.context():
            captured = self.feature_bus(
                CommandCapturePayment(order_id=dto.order_id, amount=dto.amount),
                ResponseCapturePayment,
            )
            if dto.order_id.startswith("SOLD-OUT"):
                raise StockGone(f"{dto.order_id}: the last unit was sold meanwhile")
        return ResponsePayOrder(payment_id=captured.payment_id)


started: list[ExecutionStarted] = []
completed: list[ExecutionCompleted] = []
failed: list[ExecutionFailed] = []
payments.on_start(started.append)
payments.on_completion(completed.append)
payments.on_failure(failed.append)
```

### A payment that commits

Both executions complete, and the domain fact reaches the broker after the commit, caused by the
Feature that recorded it and in the flow of the order.

```python
with payments.context({"tenant_id": "acme"}):
    paid = payments(CommandPayOrder(order_id="O-1", amount=120), ResponsePayOrder)

assert [one.use_case for one in started] == [
    "payments.CommandPayOrder",
    "payments.CommandCapturePayment",
]
capture, pay_order = completed
assert capture.use_case == "payments.CommandCapturePayment"
assert pay_order.use_case == "payments.CommandPayOrder"
assert capture.context["tenant_id"] == "acme" and capture.dto == {"order_id": "O-1", "amount": 120}

[fact] = broker.sent
assert isinstance(fact, PaymentCaptured) and fact.entity_id == paid.payment_id
assert fact.causation_id == capture.execution_id          # the execution that recorded it
assert fact.correlation_id == pay_order.execution_id      # the flow PayOrder heads
```

### A payment that rolls back

The Feature's completion is still announced: it really answered. The failure is announced once,
naming the use case that raised. The domain fact never leaves.

```python
started.clear()
completed.clear()

with pytest.raises(StockGone) as refused:
    payments(CommandPayOrder(order_id="SOLD-OUT-2", amount=80))

assert [one.use_case for one in completed] == ["payments.CommandCapturePayment"]
[failure] = failed
assert failure.use_case == "payments.CommandPayOrder" and failure.error_type == "StockGone"
assert failure.kind == "domain" and failure.fault is False
assert refused.value.failure_id == failure.id
assert len(broker.sent) == 1                               # still only O-1's payment
```

### A listener that hears less, and one that breaks

```python
pages: list[ExecutionFailed] = []
payments.on_failure(pages.append, when=Condition(field="fault", value=True))


def broken_audit(completed_execution: ExecutionCompleted) -> None:
    raise RuntimeError("the audit store is down")


payments.on_completion(broken_audit)

answer = payments(CommandPayOrder(order_id="O-3", amount=60), ResponsePayOrder)
assert answer.payment_id                                   # the broken listener changed nothing

with pytest.raises(StockGone):
    payments(CommandPayOrder(order_id="SOLD-OUT-4", amount=10))
assert pages == []                                         # a domain refusal pages nobody
```

### A start is what was asked, before anybody changed it

```python
from typing import Any

shop = BoundedContext("shop-signals", log_after_execution=False)
asked: list[ExecutionStarted] = []
handled: list[str] = []


class CommandReserve(DataTransferObject):
    order_id: str


@shop.feature(CommandReserve)
class Reserve(Feature):
    def execute(self, dto: CommandReserve) -> None:
        handled.append(dto.order_id)


@shop.interceptor(CommandReserve)
def renumbered(dto: CommandReserve, call_next: Any) -> Any:
    return call_next(dto.model_copy(update={"order_id": "O-7/2"}))


shop.on_start(asked.append)
shop(CommandReserve(order_id="O-7"))

assert asked[0].dto == {"order_id": "O-7"}                 # as it was handed
assert handled == ["O-7/2"]                                # as the handler received it
```

### Another bus hears them, and the whole process

A signal is an event, so a bus registers it as any other. What that bus runs because of it is not
announced again.

```python
from sincpro_framework.bus_pipeline.incomes.listeners import start_listeners
from sincpro_framework.bus_pipeline.outcomes.listeners import completion_listeners, failure_listeners
from sincpro_framework.event_driven import Publisher, Subscriber
from sincpro_framework.event_driven.adapters.sync_queue import SyncQueue

operations = BoundedContext("operations", log_after_execution=False)
incidents: list[ExecutionFailed] = []


@operations.feature(ExecutionFailed)
class OpenIncident(Feature):
    def execute(self, dto: ExecutionFailed) -> None:
        incidents.append(dto)


payments.publish_failures(to=Publisher(SyncQueue(Subscriber(operations))))
everywhere: list[ExecutionStarted | ExecutionCompleted | ExecutionFailed] = []
for listeners in (start_listeners, completion_listeners, failure_listeners):
    listeners.subscribe(everywhere.append)                 # every bus of the process

with pytest.raises(StockGone):
    payments(CommandPayOrder(order_id="SOLD-OUT-5", amount=10))
assert [one.dto["order_id"] for one in incidents] == ["SOLD-OUT-5"]
assert [type(one).__name__ for one in everywhere if one.bus == "payments"] == [
    "ExecutionStarted", "ExecutionStarted", "ExecutionCompleted", "ExecutionFailed"
]                                                          # the order, its payment, and how each ended
for listeners in (start_listeners, completion_listeners, failure_listeners):
    listeners.clear()
```

## Reference

### Execution signal or domain event

| | Execution signal | Domain event |
|---|---|---|
| Says | A use case began, answered or failed | A business fact happened to an aggregate |
| Named by | The framework: `sincpro.execution.v1.*` | The project: `payments.payment.v1.captured` |
| Produced by | The bus, around every use case | The aggregate, with `record(...)` |
| Timing | Immediately, in the execution's thread | After the commit (`PublishOnCommit`) |
| Rollback | Announced anyway: the execution happened | Removed with the change |
| Stored | Nowhere | In the bounded context's event table, with the change |
| Delivery | Best effort; a failing listener is logged | At least once; `redeliver` re-sends; consumers deduplicate by `id` |
| Use it for | Metrics, audit of calls, alerts, operational coordination that tolerates loss | Integration, side effects other contexts depend on, sagas |

### Listening

| API | Hears |
|---|---|
| `payments.on_start(listener, use_cases=None, when=None)` | `ExecutionStarted` of this bus |
| `payments.on_completion(listener, use_cases=None, when=None)` | `ExecutionCompleted` of this bus |
| `payments.on_failure(listener, use_cases=None, when=None)` | `ExecutionFailed` of this bus |
| `payments.publish_starts(to, ...)`, `payments.publish_completions(to, ...)`, `payments.publish_failures(to, ...)` | Hands the same events to a `Publisher`; a failed delivery is logged |
| `start_listeners`, `completion_listeners`, `failure_listeners` | Every bus of the process: `.subscribe(listener, use_cases, when)`, `.unsubscribe(listener)`, `.clear()`, `.listening()` |

All three decorate as well: `@payments.on_failure` above a function registers it. `use_cases` takes
Command classes or names (`"payments.CommandPayOrder"`); `when` takes a `Condition`, `All`,
`Any`, `Not`, their JSON, or a list that must all hold.

### Fields of every execution signal

| Field | Meaning |
|---|---|
| `use_case` | The DTO's identity: `payments.CommandPayOrder` |
| `bus` | The name of the bounded context it ran in |
| `level` | `feature` or `application_service` |
| `dto` | The DTO as JSON values, as it was handed |
| `execution_id` | The execution it is about; the same in its start and its end |
| `context` | What the flow carried: the keys that travel |
| `causation_id`, `correlation_id` | As a `DomainEvent`: caused by the execution, in its flow |
| `id`, `created_at` | The signal's own identity and time |

| Signal | Adds |
|---|---|
| `ExecutionStarted` (`sincpro_framework.bus_pipeline.incomes.events`) | nothing |
| `ExecutionCompleted` (`sincpro_framework.bus_pipeline.outcomes.events`) | `response` (JSON values), `response_type` |
| `ExecutionFailed` (`sincpro_framework.bus_pipeline.outcomes.events`) | `escaped_from`, `error_type`, `error`, `kind` (a `FailureKind` value), `fault`, `retry_after` (seconds or `None`) |

## What it does not do, and known limits

- **Execution signals are not durable.** A process that dies mid-call loses them. A job that must
  not lose a fact uses a domain event.
- **No retry of a listener.** A listener that fails is logged once and skipped for that signal.
- **A slow listener slows the call.** Listeners run synchronously in the execution's thread. Hand
  heavy work to a `Publisher` over a queue with `publish_*`.
- **A completion is not a commit.** `ExecutionCompleted` for a nested Feature is announced before
  its parent's unit of work commits, and stays announced after a rollback.
- **Answered and caught failures are silent.** A failure an error handler answers produces neither
  `ExecutionCompleted` nor `ExecutionFailed`. A failure an ApplicationService catches and handles
  in its own code produces nothing either.
- **Compensation is the application's.** Across services with separate databases, undoing an
  earlier step is a business operation of the context that owns it, triggered by a domain event or
  a failure listener. The signals report; they do not coordinate a saga.

[Execution lifecycle](execution.md) · [Failures](failures.md) ·
[Domain events and delivery](../application_components/events.md) ·
[Event envelope](../../sincpro_framework/bus_pipeline/events.py) ·
[Outcomes implementation](../../sincpro_framework/bus_pipeline/outcomes/outcomes.py) ·
[Listeners](../../sincpro_framework/bus_pipeline/listeners.py) ·
[Listener tests](../../tests/bus_pipeline/test_listeners.py) ·
[Outcome tests](../../tests/bus_pipeline/outcomes/test_outcomes.py) ·
[Income tests](../../tests/bus_pipeline/incomes/test_incomes.py)
