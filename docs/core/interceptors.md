# Interceptors

Interceptors run around a handler. Their order matters when one derives context or changes the result another sees. Use them for execution policy that applies to several operations. Keep business invariants close to the affected model, where direct and wrapped calls can share the same rule.

## Why order changes observable behavior

Suppose one interceptor checks access and another can answer a cached read. If the cache can return before the access check runs, a hit follows a different path from a miss. Choose the ordering and key scope together, then exercise both paths with two callers. The same principle applies whenever one wrapper can answer without invoking the next.

An interceptor can invoke the continuation, decline it or produce a response. Select the operations it applies to and verify the path where an inner operation fails. Use [execution signals](signals.md) for observations that should not determine the result.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### The contract

```python
from sincpro_framework import CallNext, DataTransferObject, Feature, UseFramework


class CommandCreateInvoice(DataTransferObject):
    customer_id: str
    total: int
    due_days: int = 0


class ResponseCreateInvoice(DataTransferObject):
    invoice_id: str
    due_days: int
    note: str = ""


def new_billing() -> UseFramework:
    billing = UseFramework("billing", log_after_execution=False)

    @billing.feature(CommandCreateInvoice)
    class CreateInvoice(Feature):
        def execute(self, dto: CommandCreateInvoice) -> ResponseCreateInvoice:
            return ResponseCreateInvoice(invoice_id=f"F-{dto.customer_id}", due_days=dto.due_days)

    return billing
```

```python
billing = new_billing()


@billing.interceptor(CommandCreateInvoice)
def thirty_days_by_default(
    dto: CommandCreateInvoice, call_next: CallNext[ResponseCreateInvoice]
) -> ResponseCreateInvoice:
    adjusted = dto if dto.due_days else dto.model_copy(update={"due_days": 30})
    return call_next(adjusted)


answer = billing(CommandCreateInvoice(customer_id="acme", total=100), ResponseCreateInvoice)
assert answer.due_days == 30
```

### Veto: a credit check

```python
from sincpro_framework.ddd import exceptions

billing = new_billing()
blocked = {"moroso"}


@billing.interceptor(CommandCreateInvoice)
def credit_check(
    dto: CommandCreateInvoice, call_next: CallNext[ResponseCreateInvoice]
) -> ResponseCreateInvoice:
    if dto.customer_id in blocked:
        raise exceptions.DomainError(f"{dto.customer_id} has no credit")
    return call_next(dto)


try:
    billing(CommandCreateInvoice(customer_id="moroso", total=100))
    raise AssertionError("the credit check should have refused it")
except exceptions.DomainError:
    pass
```

### Audit: every Command, who asked and what came back

```python
from typing import Any

billing = new_billing()
audit_trail: list[dict[str, Any]] = []


@billing.interceptor()
def audit(dto: Any, call_next: CallNext[Any]) -> Any:
    response = call_next(dto)
    audit_trail.append({
        "command": type(dto).__name__,
        "user": billing.current_context().get("user_id"),
        "response": response,
    })
    return response


with billing.context({"user_id": "ana"}):
    billing(CommandCreateInvoice(customer_id="acme", total=100))

assert audit_trail[0]["command"] == "CommandCreateInvoice"
assert audit_trail[0]["user"] == "ana"
```

### Idempotency: the same request twice runs once

```python
billing = new_billing()
answered: dict[str, Any] = {}
executions: list[str] = []


@billing.interceptor(CommandCreateInvoice)
def idempotent(
    dto: CommandCreateInvoice, call_next: CallNext[ResponseCreateInvoice]
) -> ResponseCreateInvoice:
    key = billing.current_context().get("idempotency_key")
    if key in answered:
        return answered[key]
    executions.append(dto.customer_id)
    response = call_next(dto)
    if key:
        answered[key] = response
    return response


for _ in range(2):
    with billing.context({"idempotency_key": "req-7"}):
        billing(CommandCreateInvoice(customer_id="acme", total=100))

assert executions == ["acme"]
```

### Cache: a query answered without the handler

```python
class QueryPrice(DataTransferObject):
    product: str


class ResponsePrice(DataTransferObject):
    price: int


catalog = UseFramework("catalog", log_after_execution=False)
lookups: list[str] = []


@catalog.feature(QueryPrice)
class GetPrice(Feature):
    def execute(self, dto: QueryPrice) -> ResponsePrice:
        lookups.append(dto.product)
        return ResponsePrice(price=30)


cache: dict[str, ResponsePrice] = {}


@catalog.interceptor(QueryPrice)
def cached(dto: QueryPrice, call_next: CallNext[ResponsePrice]) -> ResponsePrice:
    key = dto.model_dump_json()                  # the query's values are its identity
    if key not in cache:
        cache[key] = call_next(dto)
    return cache[key]


for _ in range(3):
    assert catalog(QueryPrice(product="coffee"), ResponsePrice).price == 30

assert lookups == ["coffee"]
```

### Retry: a lost race tries again on fresh data

```python
from sincpro_framework.ddd import exceptions


class CommandPostEntry(DataTransferObject):
    entry_id: str


ledger = UseFramework("ledger", log_after_execution=False)
attempts: list[int] = []


@ledger.feature(CommandPostEntry)
class PostEntry(Feature):
    def execute(self, dto: CommandPostEntry) -> None:
        attempts.append(len(attempts) + 1)
        if len(attempts) < 3:
            raise exceptions.StaleAggregate(f"entry {dto.entry_id} changed meanwhile")


@ledger.interceptor(CommandPostEntry)
def retry_when_stale(dto: CommandPostEntry, call_next: CallNext[None]) -> None:
    for attempt in range(3):
        try:
            return call_next(dto)
        except exceptions.StaleAggregate:
            if attempt == 2:
                raise
    return None


ledger(CommandPostEntry(entry_id="e-1"))
assert attempts == [1, 2, 3]
```

### Feature flag: a behaviour on for some tenants only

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


with billing.context({"tenant_id": "acme"}):
    assert billing(CommandCreateInvoice(customer_id="c1", total=1), ResponseCreateInvoice).note

with billing.context({"tenant_id": "globex"}):
    assert not billing(CommandCreateInvoice(customer_id="c1", total=1), ResponseCreateInvoice).note
```

### Timing: how long each Command takes

```python
import time

billing = new_billing()
durations: dict[str, float] = {}


@billing.interceptor()
def timed(dto: Any, call_next: CallNext[Any]) -> Any:
    started = time.perf_counter()
    try:
        return call_next(dto)
    finally:
        durations[type(dto).__name__] = time.perf_counter() - started


billing(CommandCreateInvoice(customer_id="acme", total=100))
assert "CommandCreateInvoice" in durations
```

### Replacing a use case: `replaces=`

```python
class CommandComputeTax(DataTransferObject):
    amount: int


class ResponseComputeTax(DataTransferObject):
    tax: int


tax = UseFramework("tax", log_after_execution=False)


@tax.feature(CommandComputeTax)
class ComputeTax(Feature):                                   # the core
    def execute(self, dto: CommandComputeTax) -> ResponseComputeTax:
        return ResponseComputeTax(tax=dto.amount * 13 // 100)


@tax.feature(CommandComputeTax, replaces=ComputeTax)         # an addon
class ComputeTaxBolivia(Feature):
    def execute(self, dto: CommandComputeTax) -> ResponseComputeTax:
        return ResponseComputeTax(tax=dto.amount * 16 // 100)


assert tax(CommandComputeTax(amount=100), ResponseComputeTax).tax == 16
```

### Order, replacing, switching off

```python
order: list[str] = []


def audit(dto: Any, call_next: CallNext[Any]) -> Any:
    order.append("audit")
    return call_next(dto)


def limits(dto: Any, call_next: CallNext[Any]) -> Any:
    order.append("limits")
    return call_next(dto)


def limits_by_segment(dto: Any, call_next: CallNext[Any]) -> Any:
    order.append("limits by segment")
    return call_next(dto)


def trace(dto: Any, call_next: CallNext[Any]) -> Any:
    order.append("trace")
    return call_next(dto)


extended = new_billing()
extended.interceptor(CommandCreateInvoice, sequence=50)(audit)
extended.interceptor(CommandCreateInvoice)(limits)
extended.interceptor(CommandCreateInvoice, replaces=limits)(limits_by_segment)
extended.interceptor(CommandCreateInvoice, before=[limits_by_segment])(trace)
extended.without_interceptor(audit)

assert extended(CommandCreateInvoice(customer_id="acme", total=5), ResponseCreateInvoice)
assert order == ["trace", "limits by segment"]
```

### A class, its dependencies injected

```python
from sincpro_framework import DataTransferObject, Feature, Interceptor, UseFramework
from sincpro_framework.bus_pipeline.interceptors import CallNext


class CommandShip(DataTransferObject):
    customer: str


class Blocklist:
    def allows(self, customer: str) -> bool:
        return customer != "blocked"


class Refused(Exception):
    pass


shipping = UseFramework("shipping-interceptor-class", log_after_execution=False)
shipping.add_dependency("blocklist", Blocklist())


@shipping.feature(CommandShip)
class Ship(Feature):
    def execute(self, dto: CommandShip) -> str:
        return f"shipped to {dto.customer}"


@shipping.interceptor(CommandShip)
class CheckBlocklist(Interceptor):          # a context's own base: class Interceptor(_Interceptor, Deps)
    blocklist: Blocklist

    def intercept(self, dto: CommandShip, call_next: CallNext[str]) -> str:
        if not self.blocklist.allows(dto.customer):
            raise Refused(dto.customer)
        return call_next(dto)


assert shipping(CommandShip(customer="acme")) == "shipped to acme"
```

### Every subclass of a base

```python
class WriteCommand(DataTransferObject):
    company_id: int = 0


class CommandCreateLead(WriteCommand):
    name: str


crm = UseFramework("crm-interceptor-subclasses", log_after_execution=False)
writes: list[str] = []


@crm.feature(CommandCreateLead)
class CreateLead(Feature):
    def execute(self, dto: CommandCreateLead) -> None:
        return None


@crm.interceptor(WriteCommand, subclasses=True)
def every_write(dto: WriteCommand, call_next: CallNext[None]) -> None:
    writes.append(type(dto).__name__)
    return call_next(dto)


crm(CommandCreateLead(name="Juan"))
assert writes == ["CommandCreateLead"]
```

### What runs, answered

```python
from sincpro_framework.introspection import features

billing = new_billing()
billing.interceptor()(timed)
billing.interceptor(CommandCreateInvoice)(credit_check)
billing.build_root_bus()

assert [name.rsplit(".", 1)[-1] for name in features(billing)["CommandCreateInvoice"].interceptors] == [
    "timed",
    "credit_check",
]
```

```python
from sincpro_framework.introspection import describe

handling = describe(tax, CommandComputeTax)
assert handling.type is ComputeTaxBolivia
assert [name.rsplit(".", 1)[-1] for name in handling.replaces] == ["ComputeTax"]
```

### Migration note: middleware (removed)

```python
def validate(dto: Any, call_next: CallNext[Any]) -> Any:     # was: def validate(dto): ...; return dto
    if getattr(dto, "amount", 1) <= 0:
        raise ValueError("amount must be positive")
    return call_next(dto)


migrated = new_billing()
migrated.interceptor()(validate)                              # was: migrated.add_middleware(validate)
assert migrated(CommandCreateInvoice(customer_id="acme", total=5), ResponseCreateInvoice)
```
