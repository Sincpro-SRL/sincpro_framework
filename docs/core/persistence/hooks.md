# Repository hooks

Repository hooks implement a policy around persistence operations. Their ordering, resolution and scope are part of the write path. Put invariants in the model when they must apply before persistence and when they are meaningful outside the repository.

## Choose the point at which a policy observes a write

A hook can see a repository operation while its enclosing transaction is still open. Sending an irreversible notification there could announce a change that later rolls back. Use a hook for behavior tied to the write path and follow [publication after commit](../../application_components/events.md#record-and-publish) for external delivery.

Use the examples to see how the hook receives work, enters the operation and interacts with transaction ownership. Use [transactions](transactions.md) for commit and rollback semantics.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

```python
from sincpro_framework.ddd import exceptions
from dataclasses import dataclass
from typing import TypedDict

from sincpro_framework import UseFramework
from sincpro_framework.ddd import Entity, Hook, Hooks
from sincpro_framework.data_layer.repositories import MemoryRepository


@dataclass
class Invoice(Entity):
    total: int = 0


@dataclass
class CreditNote(Entity):
    total: int = 0


class BillingClient:
    def allows(self, total: int) -> bool:
        return total < 1_000


class DependencyContextType:  # what the bounded context registers, declared once
    billing: BillingClient
    trail: list[str]


class BillingContext(TypedDict, total=False):  # what a request carries, declared once
    user_id: str


class BillingHook(Hook[BillingContext], DependencyContextType):
    """The bounded context's base hook, typed as its Feature is: `self.<dependency>` from
    `DependencyContextType`, `self.context` from `Hook[BillingContext]`, and `self.bus`."""


billing = UseFramework("billing", log_after_execution=False)
billing.add_dependency("billing", BillingClient())
billing.add_dependency("trail", [])

billing_hooks = Hooks(None).inject(billing)


@billing_hooks.on(Invoice)
class InvoiceMustBalance(BillingHook):
    def before_save(self, invoice: Invoice) -> None:
        if not self.billing.allows(invoice.total):
            raise exceptions.DomainError(f"billing refused {invoice.total}")
        self.trail.append("balances")


repository = MemoryRepository(hooks=billing_hooks)
repository.save(Invoice(total=100))
assert billing.deps.trail == ["balances"]
```

### Which aggregates a hook is for

```python
documents_hooks = Hooks(None).inject(billing)


@documents_hooks.on([Invoice, CreditNote])  # each one listed
class AuditsDocuments(BillingHook):
    def after_save(self, record: Entity) -> None:
        self.trail.append(f"audited {type(record).__name__}")


billing.deps.trail.clear()
MemoryRepository(hooks=documents_hooks).save(CreditNote(total=5))
assert billing.deps.trail == ["audited CreditNote"]
```

### Dependencies, the request, and the lifetime

```python
from sincpro_framework import DataTransferObject, Feature


@dataclass
class Customer(Entity):
    credit_limit: int = 0


@dataclass
class SalesOrder(Entity):
    customer_id: str = ""
    total: int = 0
    currency: str = "BOB"


class QueryExchangeRate(DataTransferObject):
    currency: str


class ResponseExchangeRate(DataTransferObject):
    rate: int


class SalesDependencies:
    customers: MemoryRepository


class SalesHook(Hook, SalesDependencies):
    """The sales context's base hook."""


sales = UseFramework("sales", log_after_execution=False)
sales.add_dependency("customers", MemoryRepository(Customer(id="c1", credit_limit=1_000)))


@sales.feature(QueryExchangeRate)
class ExchangeRate(Feature):
    def execute(self, dto: QueryExchangeRate) -> ResponseExchangeRate:
        return ResponseExchangeRate(rate=7 if dto.currency == "USD" else 1)


sales_hooks = Hooks(None).inject(sales)


@sales_hooks.on(SalesOrder)
class RespectsTheCreditLimit(SalesHook):
    def before_save(self, order: SalesOrder) -> None:
        customer = self.customers.get(Customer, order.customer_id)  # another repository
        rate = self.bus(QueryExchangeRate(currency=order.currency), ResponseExchangeRate).rate
        if customer is None or order.total * rate > customer.credit_limit:
            raise exceptions.DomainError(f"over the credit limit, asked by {self.context.get('user_id')}")


orders = MemoryRepository(hooks=sales_hooks)
with sales.context({"user_id": "ana"}):
    orders.save(SalesOrder(customer_id="c1", total=900))  # 900 BOB: within the limit
    try:
        orders.save(SalesOrder(customer_id="c1", total=200, currency="USD"))  # 1 400 BOB
        raise AssertionError("over the limit")
    except exceptions.DomainError as refused:
        assert "asked by ana" in str(refused)
```

### The order several hooks run in

```python
ordering = Hooks(None)


@ordering.on(Invoice, sequence=20)
class Late(Hook):
    def before_save(self, invoice: Invoice) -> None: ...


@ordering.on(Invoice)
class Ordinary(Hook):
    def before_save(self, invoice: Invoice) -> None: ...


@ordering.on(Invoice, sequence=5)
class Early(Hook):
    def before_save(self, invoice: Invoice) -> None: ...


@ordering.on(Invoice, sequence=99, before=Early)
class FirstOfAll(Hook):
    def before_save(self, invoice: Invoice) -> None: ...


assert [hook.__name__ for hook in ordering] == ["FirstOfAll", "Early", "Ordinary", "Late"]
```

### Replacing, extending, switching off

```python
core_hooks = Hooks(None).inject(billing)


@core_hooks.on(Invoice)
class Numbers(BillingHook):
    def before_save(self, invoice: Invoice) -> None:
        self.trail.append("numbers")

    def after_save(self, invoice: Invoice) -> None:
        self.trail.append("announces")


@core_hooks.on(Invoice)
class Audits(BillingHook):
    def after_save(self, invoice: Invoice) -> None:
        self.trail.append("audits")


def saved_with(hooks: Hooks, invoice: Invoice) -> list[str]:
    billing.deps.trail.clear()
    MemoryRepository(hooks=hooks).save(invoice)
    return list(billing.deps.trail)


extending = Hooks(None)


@extending.on(Invoice, extends=Numbers)
class NumbersWhenPositive(Numbers):
    def before_save(self, invoice: Invoice) -> None:
        self.trail.append("checks first")
        if invoice.total > 0:
            super().before_save(invoice)


extended = core_hooks.combined_with(extending)
assert saved_with(extended, Invoice(total=5)) == ["checks first", "numbers", "announces", "audits"]
assert saved_with(extended, Invoice(total=0)) == ["checks first", "announces", "audits"]

replacing = Hooks(None)


@replacing.on(Invoice, replaces=Numbers)
class NumbersBySeries(BillingHook):
    def before_save(self, invoice: Invoice) -> None:
        self.trail.append("numbers by series")


replaced = core_hooks.combined_with(replacing)
assert saved_with(replaced, Invoice(total=5)) == ["numbers by series", "audits"]
assert replaced.replacements == {
    f"{__name__}.NumbersBySeries": (f"{__name__}.Numbers",)
}

assert saved_with(core_hooks.without(Audits), Invoice(total=5)) == ["numbers", "announces"]
assert saved_with(core_hooks, Invoice(total=5)) == ["numbers", "announces", "audits"]
```

### What is refused, and what is only said

```python
from sincpro_framework import exceptions

refusals = Hooks(None)
try:

    @refusals.on(Invoice, extends=Numbers)
    class NotASubclass(BillingHook):
        def before_save(self, invoice: Invoice) -> None: ...

    raise AssertionError("extends needs a subclass")
except exceptions.ProgrammingError as refused:
    assert "has to be a subclass" in str(refused)
```
