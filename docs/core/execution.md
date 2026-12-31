# Execution lifecycle

Every use case of a bounded context runs the same way: a caller hands a DTO to the context's bus,
the bus finds the one handler registered for that DTO's class, and it wraps the handler in the
same identity, controls and observations every time. This page explains that path, the two kinds
of handler, and the identity each execution carries.

## The problem: a checkout written three times

A sales team exposes checkout over REST, over a queue consumer and from a nightly retry job. The
checkout reserves stock and charges a card. Without a common runtime, each entrance grows its
own copy of the work around the business logic: reading the tenant, checking permissions,
logging, timing, mapping errors to its own status codes.

The copies drift. The REST view checks credit before charging; the queue consumer forgot. The
retry job logs "checkout failed" with no way to tell which of last night's 400 runs it was. When
the card is declined, the support engineer finds a log line for the charge and another for the
reservation, and nothing that says both belong to the same order's checkout.

The team needs one place where a use case is dispatched, one ordered set of hooks around it, and
an identity that links a checkout to the reservation and the charge it caused.

## The engineering concept

The request is an object: the GoF **Command** pattern. A **Command Bus**, also known as a
**mediator**, routes each command object to exactly one handler, so callers depend on the
command, never on the handler (Jimmy Bogard's [MediatR](https://github.com/jbogard/MediatR) and
PHP's [Tactician](https://tactician.thephpleague.com/) are the common references). The handler is
an **application service** in Fowler's [Service Layer](https://martinfowler.com/eaaCatalog/serviceLayer.html)
sense, and a **use case interactor** in Robert C. Martin's
[Clean Architecture](https://blog.cleancoder.com/uncle-bob/2012/08/13/the-clean-architecture.html).
In Alistair Cockburn's [Hexagonal Architecture](https://alistair.cockburn.us/hexagonal-architecture/)
the bus is the driving port: every adapter (REST, gRPC, a queue, a cron) enters the application
through it.

Commands and queries both travel as DTOs; the separation of reads and writes that
[CQRS](https://martinfowler.com/bliki/CQRS.html) describes is a property of each DTO, not of a
second bus.

To link the work an execution causes, messaging systems carry a
[Correlation Identifier](https://www.enterpriseintegrationpatterns.com/patterns/messaging/CorrelationIdentifier.html)
(Hohpe & Woolf, *Enterprise Integration Patterns*). Event-sourcing practice adds a
**causation id**: the id of the message that directly caused this one. Together they rebuild the
tree of a whole flow from its parts.

## How the industry solves it, and the alternatives

| Approach | What wraps the use case | Trade-off |
|---|---|---|
| MediatR (.NET) | `IRequestHandler` per request; `IPipelineBehavior` wraps every handler | One handler per request and ordered behaviors. Identity, failure classification and transport mapping are left to the application |
| Spring application services | `@Service` classes; `@Transactional` and other aspects through AOP proxies | Mature and declarative. The cross-cutting behavior lives in proxies, invisible at the call site, and the transaction boundary is a method annotation |
| Django views calling services (the [HackSoft styleguide](https://github.com/HackSoftware/Django-Styleguide)) | Plain functions called from views, tasks and commands | Simple. Every entrance repeats the work around the call: context, logging, error mapping |
| NestJS CQRS | `CommandBus` and `QueryBus` with handler classes | Typed dispatch close to MediatR. Interceptors live on the HTTP layer, not around each command |

## How Sincpro does it, where it differs, and why

**One object per bounded context.** `BoundedContext("sales")` is the bounded context, and a call is
`sales(command)` or `sales(command, Response)`; the response type only informs the type checker.
Its bus routes by the DTO's class to the single handler registered for it. A DTO registered twice
is refused (`DTOAlreadyRegistered`); an unregistered DTO raises `UnknownDTOToExecute`, most often
because the handler's module was never imported.

**Two layers of handler.** A **Feature** is one atomic use case: it reserves the stock or it
charges the card. An **ApplicationService** orchestrates: it receives a `feature_bus` and runs
Features through it. Both receive the dependencies registered with `add_dependency` as attributes.
Each handler is built once per generation of the bus and serves every execution on every thread,
so request data lives in local variables and in `self.context`, never on `self`.

**The same path, whichever layer.** The Feature bus and the ApplicationService bus run the same
steps, so a Feature called directly and a Feature called by an ApplicationService are observed,
guarded and identified identically. A Feature run by an ApplicationService is an execution of
its own, not an implementation detail of its parent.

**Control and observation are separate contracts.** Context providers, `requires_context`,
interceptors and error handlers are **control**: they run in the call, in order, and change the
answer. Incomes, outcomes, spans, metrics and error reports are **observation**: they never change
the answer, and a listener that raises is logged and skipped. MediatR mixes both in its pipeline
behaviors; Sincpro keeps them apart so an observer cannot break a checkout.

**Identity is born in the bus.** Every execution of a use case gets an `execution_id` (UUID v7 by
default). Its `causation_id` is what directly caused it: the parent execution, the event it
handles, or what the entrance was handed. Its `correlation_id` is the flow: the cause's
correlation, else the cause's own id, else its own id. One rule (`Chain.after`) computes the pair
for executions and for domain events, so an event's `causation_id` names the execution that
recorded it and nothing has to be stitched by hand.

**Ids from outside win.** An entrance that already has a request id passes it as
`correlation_id` (or `execution_id` for the root) in the context, and the bus keeps it. A project
with its own id scheme hands a generator to `execution_ids(...)`.

**Failures are judged and reported once.** The handler that raised describes the failure on its
span and sends it to the error tracker. Each layer's error handler (`add_feature_error_handler`,
`add_app_service_error_handler`, then `add_global_error_handler`) answers it or passes it on.
Only the outermost call logs the failure that leaves it, once, and announces one
`ExecutionFailed`. See [failures and error handlers](failures.md).

**The bus does not open a transaction.** A Feature that saves through a repository joins the unit
of work in play or opens its own. An ApplicationService that must make two Features atomic opens
the unit around them ([transactions](persistence/transactions.md#join-and-commit)). The bus stays
free of persistence, so a read-only use case pays for nothing.

**Built on first use, rebuilt on change.** The first call builds the bus. A registration after
the build (a Feature, an interceptor, an error handler) produces a new generation that answers
from the next execution; an execution in progress finishes on the generation it started with.

<a id="dispatch"></a>

## The path of one call

```mermaid
flowchart TD
    A["sales(dto) — BoundedContext.__call__"] --> B{reference to a context<br/>hosted elsewhere?}
    B -- yes --> R["forward to the hosting service"]
    B -- no --> C["build or rebuild the generation,<br/>open a scope when no entrance did"]
    C --> D["FrameworkBus: mark the outermost call;<br/>route by DTO class"]
    D --> E["Feature bus or ApplicationService bus:<br/>open the execution — execution_id, causation_id, correlation_id —<br/>its span and its measurement"]
    E --> F["context providers fill the node,<br/>requires_context refuses what is missing"]
    F --> G["income: ExecutionStarted"]
    G --> H[interceptors, outermost first]
    H --> I["handler.execute — or preview for a dry run"]
    I -- answered --> J["metric, span, outcome: ExecutionCompleted"]
    I -- raised --> K["span, metric, error report,<br/>the layer's error handler answers or passes it on"]
    K -- passed on --> L["global error handler, then at the outermost call<br/>one log line and one ExecutionFailed"]
    J --> M[response to the caller]
    K -- answered --> M
    L --> N[exception to the caller]
```

An ApplicationService's `feature_bus` enters at the "Feature bus" box: each Feature it runs opens
its own execution, caused by the service's, and goes through the same steps.

## Executable example: a checkout, its identity and its controls

### The context

```python
from itertools import count

import pytest

from sincpro_framework import (
    ApplicationService,
    CallNext,
    DataTransferObject,
    Feature,
    BoundedContext,
    exceptions,
)
from sincpro_framework.ddd.exceptions import DomainError


class CommandReserveStock(DataTransferObject):
    sku: str
    quantity: int


class ResponseReserveStock(DataTransferObject):
    reservation_id: str


class CommandChargeCard(DataTransferObject):
    order_id: str
    amount: int


class ResponseChargeCard(DataTransferObject):
    charge_id: str


class CommandCheckout(DataTransferObject):
    order_id: str
    sku: str
    quantity: int
    amount: int


class ResponseCheckout(DataTransferObject):
    reservation_id: str
    charge_id: str
    declined: str = ""


class CardDeclined(DomainError):
    pass


sales = BoundedContext("sales", log_after_execution=False)
numbers = count(1)
sales.execution_ids(lambda: f"E{next(numbers)}")       # readable ids for this example
ran: list[tuple[str, str, str | None, str]] = []


def remember(handler: Feature | ApplicationService) -> None:
    execution = handler.context.execution
    ran.append(
        (execution.use_case, execution.execution_id, execution.causation_id, execution.correlation_id)
    )


@sales.feature(CommandReserveStock)
class ReserveStock(Feature):
    def execute(self, dto: CommandReserveStock) -> ResponseReserveStock:
        remember(self)
        return ResponseReserveStock(reservation_id=f"R-{dto.sku}")


@sales.feature(CommandChargeCard)
class ChargeCard(Feature):
    def execute(self, dto: CommandChargeCard) -> ResponseChargeCard:
        remember(self)
        if dto.amount > 1000:
            raise CardDeclined(f"{dto.order_id}: the card was declined")
        return ResponseChargeCard(charge_id=f"C-{dto.order_id}")


@sales.app_service(CommandCheckout)
class Checkout(ApplicationService):
    def execute(self, dto: CommandCheckout) -> ResponseCheckout:
        remember(self)
        reserved = self.feature_bus(
            CommandReserveStock(sku=dto.sku, quantity=dto.quantity), ResponseReserveStock
        )
        charged = self.feature_bus(
            CommandChargeCard(order_id=dto.order_id, amount=dto.amount), ResponseChargeCard
        )
        return ResponseCheckout(reservation_id=reserved.reservation_id, charge_id=charged.charge_id)
```

### One checkout, three executions, one flow

The ApplicationService heads the chain. Each Feature it runs is an execution of its own, caused
by the service and in its flow.

```python
done = sales(CommandCheckout(order_id="O-1", sku="A1", quantity=2, amount=300), ResponseCheckout)

assert done == ResponseCheckout(reservation_id="R-A1", charge_id="C-O-1")
assert ran == [
    ("CommandCheckout", "E1", None, "E1"),
    ("CommandReserveStock", "E2", "E1", "E1"),
    ("CommandChargeCard", "E3", "E1", "E1"),
]
```

### An identity handed in by the entrance wins

```python
ran.clear()
with sales.context({"correlation_id": "web-request-9"}):
    sales(CommandReserveStock(sku="B2", quantity=1))

assert ran == [("CommandReserveStock", "E4", None, "web-request-9")]


class CommandRefund(DataTransferObject):
    order_id: str


with pytest.raises(exceptions.UnknownDTOToExecute):
    sales(CommandRefund(order_id="O-1"))                # nobody registered a handler for it
```

### An interceptor refuses before the handler runs

The interceptor is registered after the bus was built; it wraps from the next execution.

```python
refused: list[str] = []


@sales.interceptor(CommandChargeCard)
def blocked_cards(
    dto: CommandChargeCard, call_next: CallNext[ResponseChargeCard]
) -> ResponseChargeCard:
    if dto.order_id.startswith("FRAUD"):
        refused.append(dto.order_id)
        raise CardDeclined(f"{dto.order_id}: the card is blocked")
    return call_next(dto)


ran.clear()
with pytest.raises(CardDeclined, match="blocked"):
    sales(CommandCheckout(order_id="FRAUD-3", sku="A1", quantity=1, amount=50))

assert refused == ["FRAUD-3"]
assert [one[0] for one in ran] == ["CommandCheckout", "CommandReserveStock"]   # ChargeCard never ran
```

### Observations around the call

```python
from sincpro_framework.bus_pipeline.outcomes import ExecutionFailed

trail: list[str] = []
failures: list[ExecutionFailed] = []
sales.on_start(lambda started: trail.append(f"started {started.use_case}"))
sales.on_completion(lambda completed: trail.append(f"completed {completed.use_case}"))
sales.on_failure(failures.append)

sales(CommandReserveStock(sku="C3", quantity=1))
assert trail == ["started sales.CommandReserveStock", "completed sales.CommandReserveStock"]

with pytest.raises(CardDeclined):
    sales(CommandChargeCard(order_id="O-5", amount=5000))

[declined] = failures
assert declined.use_case == "sales.CommandChargeCard" and declined.fault is False
```

### An error handler turns a failure into an answer

A failure the error handler answers is not announced as a failure, and the use case that failed
is not announced as completed: the caller received an answer that no handler returned.

```python
def declined_as_answer(error: Exception) -> ResponseCheckout:
    if isinstance(error, CardDeclined):
        return ResponseCheckout(reservation_id="", charge_id="", declined=str(error))
    raise error


sales.add_app_service_error_handler(declined_as_answer)
failures.clear()
trail.clear()

answer = sales(
    CommandCheckout(order_id="O-6", sku="A1", quantity=1, amount=9000), ResponseCheckout
)

assert answer.declined == "O-6: the card was declined"
assert failures == []
assert trail == [
    "started sales.CommandCheckout",
    "started sales.CommandReserveStock",
    "completed sales.CommandReserveStock",
    "started sales.CommandChargeCard",
]
```

## Reference

### Registering and calling

| API | Effect |
|---|---|
| `BoundedContext(name, log_after_execution=True, ...)` | The bounded context `name`; its bus is built on the first call |
| `@sales.feature(Command, replaces=None)` | Registers the decorated class as the Feature that answers `Command` |
| `@sales.app_service(Command, replaces=None)` | Registers the decorated class as the ApplicationService that answers `Command` |
| `sales.add_dependency(name, value, replaces=...)` | Injects `value` as `self.<name>` on every handler |
| `sales(dto)` / `sales(dto, Response)` | Executes `dto` and answers what its handler returned; `Response` types the answer for the IDE |
| `sales.get_async_bus()` | The async door: each call runs on one of the bus's threads |
| `self.feature_bus(dto, Response)` | Inside an ApplicationService: runs a Feature of the same bus as a child execution |
| `sales.build_root_bus()` | Builds now (or a new generation); a wiring error surfaces at this line |
| `sales.handler_of(Command)`, `sales.handlers()` | The class registered for a DTO; every registration |
| `sales.execution_ids(generator)` | Mints every `execution_id` with `generator` instead of UUID v7 |

### Controls (change the answer)

| API | Runs | See |
|---|---|---|
| `sales.context_provider(...)`, `@requires_context(...)` | Before the incomes; a missing required key raises `ContextRequired` | [context](context.md) |
| `@sales.interceptor(*Commands, replaces=, before=, after=, sequence=, subclasses=)` | Around the handler, outermost first; refuses, adjusts or answers as its policy says | [interceptors](interceptors.md) |
| `sales.add_feature_error_handler(handler)` | On a Feature's failure | [failures](failures.md) |
| `sales.add_app_service_error_handler(handler)` | On an ApplicationService's failure, including one a Feature raised inside it | [failures](failures.md) |
| `sales.add_global_error_handler(handler)` | On any failure that leaves the layer buses | [failures](failures.md) |
| `DryRunnable` with `dry_run=True` | The handler's `preview(dto)` answers instead of `execute` | [dry run](../application_components/dry-run.md) |

### Observations (never change the answer)

| API | Announces | See |
|---|---|---|
| `sales.on_start(listener)` | `ExecutionStarted` for every use case that begins, before the interceptors | [signals](signals.md) |
| `sales.on_completion(listener)` | `ExecutionCompleted` for every use case that answered | [signals](signals.md) |
| `sales.on_failure(listener)` | `ExecutionFailed`, once, for a failure that left the outermost call | [signals](signals.md) |

### Execution identity

| Field (`self.context.execution`) | Meaning |
|---|---|
| `execution_id` | This execution; UUID v7 as 32 hex characters by default |
| `causation_id` | What directly caused it: the parent execution, the event it handles, or what the entrance was handed; `None` for the head of a flow |
| `correlation_id` | The flow: the cause's correlation, else the cause's id, else its own id |
| `use_case` | The DTO class name |
| `bounded_context` | The bounded context |
| `level` | `ContextLevel.APPLICATION` or `ContextLevel.FEATURE` |
| `started_at` | Read off the UUID v7; `None` for an id minted in another format |

The context keys are `ContextKey.EXECUTION_ID`, `ContextKey.CAUSATION_ID` and
`ContextKey.CORRELATION_ID`. Outside a handler, `use_context().execution` answers the same
`Execution`, or `None`.

### Errors the bus raises

| Exception | When |
|---|---|
| `UnknownDTOToExecute` | No handler is registered for the DTO's class |
| `DTOAlreadyRegistered` | A DTO is registered twice, or as both a Feature and an ApplicationService |
| `ContextRequired` | A key the handler declared with `requires_context` is missing |

## What it does not do, and known limits

- **No transaction.** The bus never opens a database transaction; the repository's unit of work
  does.
- **No retry.** A failed execution is raised or answered once. Retrying belongs to an interceptor,
  the caller, or the entrance (a queue's redelivery).
- **One handler per DTO.** Fan-out to several handlers is what domain events and subscribers do.
- **Synchronous handlers.** `execute` is a plain method; an `async def execute` is refused when it
  is registered. Async callers use `get_async_bus()`, which runs each call on a thread.
- **An answered failure is silent on the outcomes.** When an error handler answers, neither
  `ExecutionCompleted` nor `ExecutionFailed` is announced for the use case that failed; the error
  handler's own log line is its trace.
- **A failure caught inside an ApplicationService is not announced.** An ApplicationService that
  catches a Feature's exception and goes on owns that decision; only a failure that leaves the
  outermost call produces `ExecutionFailed`.

[Bus implementation](../../sincpro_framework/bus.py) ·
[BoundedContext](../../sincpro_framework/bounded_context.py) ·
[Execution identity](../../sincpro_framework/context/services/executions.py) ·
[Feature bus tests](../../tests/core/bus/test_feature_bus.py) ·
[ApplicationService bus tests](../../tests/core/bus/test_application_bus.py) ·
[Framework bus tests](../../tests/core/bus/test_framework_bus.py) ·
[Execution identity tests](../../tests/context/test_executions.py) ·
[Error handler tests](../../tests/core/error_handler/) ·
[Execution signals](signals.md) · [Entrypoint boundary](../entrypoints/README.md)
