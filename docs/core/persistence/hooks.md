# Repository hooks

A hook is code that runs when a record of a certain kind is read, saved, removed or archived, whichever
use case did it. It has what a Feature has, the dependencies of the bus and the request in play, and it
runs inside the write: if it raises, nothing is stored.

## The problem: a rule that one door forgot

Billing has to approve every invoice above a limit. The rule is in `IssueInvoice`. Then the import of a
spreadsheet arrives, which saves invoices by another use case, and a nightly job that copies the monthly
ones. Each was written by somebody who did not know about the limit. The rule asks another system, so it
does not fit in the invoice either: an entity does not call anybody.

## The engineering concept

- A **callback of the life of a record**: the store calls it before and after each write, so it depends on
  what happens and not on who asked.
- The rule that needs only the record is not one. It belongs to the entity, as a
  [check](rules.md), and holds with no store at all.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| [Signals of Django](https://docs.djangoproject.com/en/stable/topics/signals/) | A function anywhere hears `post_save` | Nobody finds it from the model. Its order is the order of the imports |
| [Events of SQLAlchemy](https://docs.sqlalchemy.org/en/20/orm/events.html) | `before_flush`, on the session | They see every write. They hear objects and connections, and nothing of the request |
| Overriding `create` and `write` (Odoo) | Each module calls `super()` | Everything can be changed. To know what runs, one reads every module |
| A trigger of the database | SQL that runs beside the write | No program can go around it. It cannot call another system, and few find it |

## How Sincpro does it, and why

- **A class per rule, and its moments are its methods.** `before_save`, `after_read`: what a hook does is
  read in its name and in the names of its methods.
- **It is given what a Feature is given.** `self.<dependency>`, `self.context` and `self.bounded_context`, so the limit
  is asked to the system that knows it.
- **They are a collection that somebody passes.** `Repository(database, billing_hooks)`. There is no global
  list, two contexts have two collections, and a test passes the ones it wants.
- **The order and the replacing are those of [every extension point](../composition.md).** Besides, a module
  can extend one: a subclass that calls `super()`.
- **It is inside of the transaction.** What a hook writes and what it refuses are undone with the rest.
- **It cannot call itself.** A write from a hook, through the repository that is running it, is refused.

```mermaid
sequenceDiagram
    participant UseCase as Any use case
    participant Repository
    participant Hooks as Hooks of Invoice, in order
    participant Store
    UseCase->>Repository: save(invoice)
    Repository->>Repository: computed fields and checks of the invoice
    Repository->>Hooks: before_save, before_create or before_update
    Hooks-->>Repository: one raises: nothing is stored
    Repository->>Store: write
    Repository->>Hooks: after_save, after_create or after_update
    Repository-->>UseCase: the invoice
```

## Executable example

### A rule that asks another system

```python
from dataclasses import dataclass
from typing import TypedDict

from sincpro_framework import BoundedContext
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Entity, Hook, Hooks, exceptions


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
    `DependencyContextType`, `self.context` from `Hook[BillingContext]`, and `self.bounded_context`."""


billing = BoundedContext("billing", log_after_execution=False)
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


sales = BoundedContext("sales", log_after_execution=False)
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
        rate = self.bounded_context(QueryExchangeRate(currency=order.currency), ResponseExchangeRate).rate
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

### A mistake is told when the program starts

```python
refusals = Hooks(None)
try:

    @refusals.on(Invoice, extends=Numbers)
    class NotASubclass(BillingHook):
        def before_save(self, invoice: Invoice) -> None: ...

    raise AssertionError("extends needs a subclass")
except exceptions.ProgrammingError as refused:
    assert "has to be a subclass" in str(refused)
```

## Reference

### The moments

| Method | Is given | When |
|---|---|---|
| `after_read(record)` | One record | It was read, before anybody sees it. What it answers takes its place |
| `after_search(page)` | The page of a search | Once per page, after each record |
| `before_save`, `after_save` | One record | Each time it is stored, by `save` and by `upsert` |
| `before_create`, `after_create` | One record | It is stored for the first time. Not in an `upsert`: only the database knows which of the two it did |
| `before_update`, `after_update` | One record | It was already stored. Not in an `upsert` |
| `before_remove`, `after_remove` | One record | It is deleted |
| `before_archive`, `after_archive` | One record | It goes to the trash |

### The collection

| Name | What it does |
|---|---|
| `Hooks()` | A collection. It imports the package it was created in the first time a repository uses it, so each hook only has to be in a file there. `Hooks(None)` imports nothing |
| `@hooks.on(Invoice)`, `on([Invoice, CreditNote])`, `on(object)` | For one kind of record, for several, for all |
| `sequence=`, `before=`, `after=` | Its place among the others |
| `replaces=Other`, `extends=Other` | In the place of another; as a subclass that calls it |
| `hooks.inject(billing)` | Gives them the bus, where the context is composed |
| `hooks.without(One)`, `hooks.combined_with(others)` | Another collection, for a test or for a service that joins two |
| `Repository(database, hooks)`, `MemoryRepository(hooks=hooks)` | Who runs them |

## What it does not do

- **It is not where something is sent.** The transaction may still be undone. A message, an email or a call
  goes out [after the commit](../../application_components/events.md#record-and-publish).
- **It does not see a write that goes around the repository.** SQL by hand and another program do. What has
  to hold for them too is a constraint of the database.
- **It is not run by a bulk write.** `update_all` and `remove_all` change rows without reading them, so no
  hook hears them: [transactions](transactions.md).
- **It does not run in a form.** A preview and a draft store nothing. What a form has to be warned of while
  it is typed is a [check](rules.md).
- **It keeps nothing between calls.** One instance serves every request, so what belongs to one is in a local
  variable.

[Implementation](../../../sincpro_framework/ddd/repositories/hooks.py) ·
[Tests](../../../tests/ddd/repositories/) · [Rules of an entity](rules.md) · [Transactions](transactions.md)
