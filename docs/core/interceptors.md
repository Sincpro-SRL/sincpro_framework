# Interceptors

An interceptor is code that runs around a use case without being in it: a check before it, a note after
it, an answer in its place. It is registered on the bus for one Command, for several or for all of them,
and it runs whichever way the use case was called.

## The problem: the same ten lines in thirty use cases

Sales asks that a customer with no credit cannot be invoiced. There are four ways to issue an invoice, and
the check is written in three. An auditor asks who issued each one, and somebody adds two lines to each
handler, so what was a rule of billing now has a line of audit at the end. A customer in another country
needs one more step, and the module is copied to add it.

## The engineering concept

- It is a [Decorator](https://refactoring.guru/design-patterns/decorator): something with the same shape as
  what it wraps, that adds to it and calls it.
- Around messages it is known as a *behavior* or a *middleware*, as in
  [MediatR](https://github.com/jbogard/MediatR/wiki/Behaviors), and around methods as
  [aspect-oriented programming](https://docs.spring.io/spring-framework/reference/core/aop.html).

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| Middleware of the web framework | Wraps the request | Good for HTTP. A queue, a cron and another use case go around it |
| Aspects of Spring | An annotation, and a proxy around the method | Nothing in the code says it. What runs, and in which order, is found with a debugger |
| [Interceptors of NestJS](https://docs.nestjs.com/interceptors) | Around a route or a controller | Close to this one, on the web layer |
| Inheritance: the odd method `super()` calls | Each module overrides and calls the one below | The way of Odoo. Every method is an extension point, and the order is the order of installation |

## How Sincpro does it, and why

- **It wraps the use case and not the route.** Whoever calls the Command meets it: HTTP, a queue, a cron,
  an ApplicationService, a test.
- **It is a function of two arguments.** The DTO, and `call_next`, which goes on. Not calling it is a veto
  or an answer; calling it with another DTO changes what is asked. The class of the DTO and of the answer
  stay the same, because the bus sends each message by its class.
- **The order is said and not guessed.** `before`, `after` and `sequence`, the same three words as in every
  extension point. A cycle is refused when the bus is built.
- **One can take the place of another**, or be switched off, by its name in the code. What was asked and
  could not be done as said is a line in the log and never a failure.
- **It controls. What only looks is something else.** A listener of
  [incomes and outcomes](signals.md) cannot change the answer nor break the call.

```mermaid
flowchart LR
    Call["billing(CommandCreateInvoice)"] --> Audit["audit<br/>every Command"]
    Audit --> Credit["credit_check<br/>this Command"]
    Credit -->|call_next| Handler["CreateInvoice.execute"]
    Credit -. "no credit: raises" .-> Audit
    Handler --> Credit --> Audit --> Call
```

## Executable example

### Change what is asked

```python
from typing import Any

from sincpro_framework import CallNext, DataTransferObject, Feature, Interceptor, BoundedContext
from sincpro_framework.ddd import DomainError, StaleAggregate


class CommandCreateInvoice(DataTransferObject):
    customer_id: str
    total: int
    due_days: int = 0


class ResponseCreateInvoice(DataTransferObject):
    invoice_id: str
    due_days: int
    note: str = ""


def new_billing() -> BoundedContext:
    billing = BoundedContext("billing", log_after_execution=False)

    @billing.feature(CommandCreateInvoice)
    class CreateInvoice(Feature):
        def execute(self, dto: CommandCreateInvoice) -> ResponseCreateInvoice:
            return ResponseCreateInvoice(invoice_id=f"F-{dto.customer_id}", due_days=dto.due_days)

    return billing


billing = new_billing()


@billing.interceptor(CommandCreateInvoice)
def thirty_days_by_default(
    dto: CommandCreateInvoice, call_next: CallNext[ResponseCreateInvoice]
) -> ResponseCreateInvoice:
    return call_next(dto if dto.due_days else dto.model_copy(update={"due_days": 30}))


answer = billing(CommandCreateInvoice(customer_id="acme", total=100), ResponseCreateInvoice)
assert answer.due_days == 30
```

### Refuse it: a class, with its dependencies

A class of `Interceptor` is given the dependencies of the bus, as a Feature is.

```python
class Credit:
    def allows(self, customer_id: str) -> bool:
        return customer_id != "in-arrears"


billing = new_billing()
billing.add_dependency("credit", Credit())


@billing.interceptor(CommandCreateInvoice)
class CheckCredit(Interceptor):
    credit: Credit

    def intercept(
        self, dto: CommandCreateInvoice, call_next: CallNext[ResponseCreateInvoice]
    ) -> ResponseCreateInvoice:
        if not self.credit.allows(dto.customer_id):
            raise DomainError(f"{dto.customer_id} has no credit")
        return call_next(dto)


try:
    billing(CommandCreateInvoice(customer_id="in-arrears", total=100))
except DomainError as refused:
    assert "no credit" in str(refused)
else:
    raise AssertionError("an invoice was issued to a customer with no credit")
```

### Around every one: who asked, and what came back

```python
billing = new_billing()
audit_trail: list[tuple[str, str]] = []


@billing.interceptor()
def audit(dto: Any, call_next: CallNext[Any]) -> Any:
    response = call_next(dto)
    audit_trail.append((type(dto).__name__, str(billing.current_context().get("user_id"))))
    return response


with billing.context({"user_id": "ana"}):
    billing(CommandCreateInvoice(customer_id="acme", total=100))
assert audit_trail == [("CommandCreateInvoice", "ana")]
```

### Around every write

`subclasses=True` wraps each Command that descends from the one that is named, which nobody has to answer.

```python
class WriteCommand(DataTransferObject):
    company_id: int = 0


class CommandCreateLead(WriteCommand):
    name: str


sales = BoundedContext("sales-interceptors", log_after_execution=False)
writes: list[str] = []


@sales.feature(CommandCreateLead)
class CreateLead(Feature):
    def execute(self, dto: CommandCreateLead) -> None:
        return None


@sales.interceptor(WriteCommand, subclasses=True)
def every_write(dto: WriteCommand, call_next: CallNext[None]) -> None:
    writes.append(type(dto).__name__)
    return call_next(dto)


sales(CommandCreateLead(name="Juan"))
assert writes == ["CommandCreateLead"]
```

### Try again on what changed

```python
class CommandPostEntry(DataTransferObject):
    entry_id: str


ledger = BoundedContext("ledger", log_after_execution=False)
attempts: list[int] = []


@ledger.feature(CommandPostEntry)
class PostEntry(Feature):
    def execute(self, dto: CommandPostEntry) -> None:
        attempts.append(len(attempts) + 1)
        if len(attempts) < 3:
            raise StaleAggregate(f"entry {dto.entry_id} changed meanwhile")


@ledger.interceptor(CommandPostEntry)
def retry_when_stale(dto: CommandPostEntry, call_next: CallNext[None]) -> None:
    for _ in range(2):
        try:
            return call_next(dto)
        except StaleAggregate:
            continue
    return call_next(dto)


ledger(CommandPostEntry(entry_id="e-1"))
assert attempts == [1, 2, 3]
```

### Only for some

```python
billing = new_billing()
early_payment_discount = {"acme"}


@billing.interceptor(CommandCreateInvoice)
def early_payment(
    dto: CommandCreateInvoice, call_next: CallNext[ResponseCreateInvoice]
) -> ResponseCreateInvoice:
    response = call_next(dto)
    if billing.current_context().get("tenant_id") in early_payment_discount:
        return response.model_copy(update={"note": "2% if paid within 10 days"})
    return response


order = CommandCreateInvoice(customer_id="c1", total=1)
with billing.context({"tenant_id": "acme"}):
    assert billing(order, ResponseCreateInvoice).note
with billing.context({"tenant_id": "globex"}):
    assert not billing(order, ResponseCreateInvoice).note
```

### Which one goes first, another in its place, one switched off

```python
ran: list[str] = []


def limits(dto: Any, call_next: CallNext[Any]) -> Any:
    ran.append("limits")
    return call_next(dto)


def limits_by_segment(dto: Any, call_next: CallNext[Any]) -> Any:
    ran.append("limits by segment")
    return call_next(dto)


def trace(dto: Any, call_next: CallNext[Any]) -> Any:
    ran.append("trace")
    return call_next(dto)


extended = new_billing()
extended.interceptor(CommandCreateInvoice, sequence=50)(audit)
extended.interceptor(CommandCreateInvoice)(limits)
extended.interceptor(CommandCreateInvoice, replaces=limits)(limits_by_segment)
extended.interceptor(CommandCreateInvoice, before=[limits_by_segment])(trace)
extended.without_interceptor(audit)

assert extended(CommandCreateInvoice(customer_id="acme", total=5), ResponseCreateInvoice)
assert ran == ["trace", "limits by segment"]
```

### Ask what wraps a use case

```python
from sincpro_framework.introspection import features

assert [
    name.rsplit(".", 1)[-1]
    for name in features(extended)["CommandCreateInvoice"].interceptors
] == ["trace", "limits_by_segment"]
```

## Reference

### `@billing.interceptor(*commands, …)`

| Option | Default | Effect |
|---|---|---|
| the Commands | all of the bus | Which use cases it wraps. One that nobody answers is refused when the bus is built |
| `subclasses` | `False` | Whether it wraps the ones that descend from them too. Then, one that nobody answers is a line in the log |
| `sequence` | 10 | The lower goes first, which is the outer one |
| `before`, `after` | | Interceptors it goes outside of, or inside of |
| `replaces` | | The one whose place and order it takes |

| | |
|---|---|
| `def one(dto, call_next)` | A function. It may return without calling `call_next`, call it with another DTO of the same class, or call it more than once |
| `class One(Interceptor)`, `intercept(self, dto, call_next)` | A class, with `self.<dependency>` and `self.context` |
| `billing.without_interceptor(one)` | Switches it off, registered before or after |

One registered after the first call wraps from the next one. `features(billing)` and `describe(billing, Command)`
of [introspection](introspection.md) answer what wraps each use case, in its order.

### What the framework already brings

| You want | It is |
|---|---|
| To store the answer of a query | [Cache](../application_components/reliability/cache.md) |
| That a request sent twice runs once | [Idempotency](../application_components/reliability/idempotency.md) |
| How long each one takes, and how often it fails | [Metrics](../application_components/metrics.md) and spans: every use case has them |
| Who may run it | [Access control](../application_components/identity/README.md) |
| Its limits by customer or by minute | [Rate limits](../application_components/reliability/rate-limits.md), used inside of one |
| Another implementation of the use case | [`replaces=`](features.md) on the Feature |

## What it does not do

- **It is no place for a rule of the business.** *An invoice needs lines* is a method of the invoice: it
  holds when the invoice is built by a script, with no bus around.
- **It cannot change the class of what travels.** Another DTO class is another use case, and is called as
  one.
- **It runs inside no transaction of its own.** What it writes before `call_next` stays written if the use
  case fails, unless both are in one [unit of work](persistence/transactions.md).
- **It sees a call and not its steps.** What an ApplicationService runs inside is wrapped by the ones of
  each Command.

[Interceptor](../../sincpro_framework/bus_pipeline/interceptors/interceptor.py) ·
[Order](../../sincpro_framework/common/ordering/placement.py) ·
[Tests](../../tests/bus_pipeline/) · [Composition](composition.md) · [Signals](signals.md)
