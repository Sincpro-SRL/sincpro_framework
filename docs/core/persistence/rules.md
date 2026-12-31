# Rules of an entity

An entity says two things about its own fields: which are computed from others, with `@compute`, and what
has to be true of them, with `@check`. The framework runs both. A save stores what was computed and refuses
what is broken, and a form is told while it is typed.

## The problem: the total that was right on one screen only

A sale has lines, and a total that adds them. The screen adds them in the browser. The use case that
confirms a sale adds them again. The import takes the total that came in the file. Six months later a report
finds sales whose total is not the sum of their lines, and nobody can say which of the three did it.

The same happens with what must not be. "A confirmed sale has a delivery date" is an `if` in the use case
that confirms. The one that edits a sale can remove the date and nobody notices.

## The engineering concept

- An **invariant** is what has to be true of a record each time it is stored. If it lives in the use cases,
  it holds in the ones that remembered it.
- A record may be wrong **while it is being edited**: half of a form is empty. So the rules are asked at the
  boundary, which is the save, and not on each assignment. Martin Fowler calls it
  [contextual validation](https://martinfowler.com/bliki/ContextualValidation.html).
- When several rules are broken, whoever fixes them wants to know all at once: a
  [notification](https://martinfowler.com/articles/replaceThrowWithNotification.html) and not the first
  exception.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| The rule in each use case | An `if` before saving | Easy to read, and each new door has to remember it |
| [Validations of Active Record](https://guides.rubyonrails.org/active_record_validations.html) (Rails) | Declared on the model, run by `save` | One place, all the errors together. `update_all` and `upsert` go around them in silence |
| [`clean` of a Django model](https://docs.djangoproject.com/en/stable/ref/models/instances/#validating-objects) | A method of the model | `save()` does not call it, only a form does |
| [`@api.constrains`, `compute`, `onchange`](https://www.odoo.com/documentation/18.0/developer/reference/backend/orm.html) (Odoo) | Methods that name the fields they read | The rule knows when it has to be asked. What a screen proposes and what is computed are two mechanisms |
| [Constraints of the database](https://www.postgresql.org/docs/current/ddl-constraints.html) | `CHECK`, `UNIQUE` | No program can go around them. They see one row, and what they say is not for a person |

## How Sincpro does it, and why

- **The rule is a method of the entity that names what it reads.** `@check(lambda s: [s.delivery, s.state])`.
  From those names the framework knows when to ask it, and which field to mark when it fails: the first one,
  or the path the rule gives.
- **A computed value is another method.** `@compute(lambda s: s.total, depends=lambda s: s.lines)`. They run
  in the order they depend on each other, the lines before the sale. A circle is refused when the class is
  read.
- **The save runs all of them, always.** First what is computed, then every check, then the
  [hooks](hooks.md). What is broken comes together in one `ChecksFailed`, and nothing is stored.
- **A form runs only what a change reaches.** The same method is a warning there and a refusal in a save.
- **`editable=True` is a proposal.** It runs when what it reads changes: the payment term of the customer who
  was picked. A save never runs it, so what a person typed over it is what is stored.
- **No write goes around them in silence.** An `upsert` or an `update_all` that reaches a rule it cannot judge
  is refused before writing, and says which. `ContextKey.SKIP_CHECKS` lets it through, with a reason that is
  written to the log with who asked.

```mermaid
flowchart LR
    Form["A form: a field changed"] --> Reached["compute, and check, what the change reaches"]
    Reached --> Warning["A warning beside the field"]
    Save["save, from any use case"] --> Computed["Every computed value, lines first"]
    Computed --> Checks["Every check, lines first"]
    Checks --> Hooks["The hooks: what asks something outside"]
    Hooks --> Stored[(Stored)]
    Checks -. "one or more fail" .-> Refused["ChecksFailed: each with its field"]
```

### Where each rule goes

| The rule | Goes in |
|---|---|
| Is about one value: a positive amount, a well written tax number | The type of the field: a [value object](../domain.md) |
| Needs only the fields of the record, its lines included | `@check` on the entity, or on the line |
| Needs another aggregate, another system or who is asking | A [hook](hooks.md), `before_save` |
| Has to hold for programs that do not use this code | A constraint of the database, besides |

## Executable example

### The sale order

```python
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum

from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Entity, check, compute, exceptions, read_only, recompute

PRICES = {"desk": Decimal("100"), "chair": Decimal("40")}
TERMS = {"acme": "30 days", "walk-in": "cash"}


class SaleState(StrEnum):
    DRAFT = "draft"
    CONFIRMED = "confirmed"


@dataclass
class SaleLine:
    product: str = ""
    qty: int = 1
    price: Decimal = Decimal("0")
    amount: Decimal = Decimal("0")

    @compute(lambda line: line.price, depends=lambda line: line.product, editable=True)
    def price_of(self) -> Decimal:
        return PRICES.get(self.product, Decimal("0"))

    @compute(lambda line: line.amount, depends=lambda line: [line.qty, line.price])
    def amount_of(self) -> Decimal:
        return self.qty * self.price

    @check(lambda line: line.qty)
    def sells_something(self) -> None:
        if self.qty < 1:
            raise exceptions.InvalidValue("A line sells at least one unit")


@dataclass
class Sale(Entity):
    customer: str = ""
    payment_term: str = ""
    state: SaleState = SaleState.DRAFT
    delivery: date | None = None
    lines: list[SaleLine] = field(default_factory=list)
    total: Decimal = Decimal("0")

    @compute(lambda s: s.payment_term, depends=lambda s: s.customer, editable=True)
    def payment_term_of(self) -> str:
        return TERMS.get(self.customer, "")

    @compute(lambda s: s.total, depends=lambda s: s.lines)
    def total_of(self) -> Decimal:
        return sum((line.amount for line in self.lines), Decimal("0"))

    @check(lambda s: [s.delivery, s.state])
    def delivery_when_confirmed(self) -> None:
        if self.state == SaleState.CONFIRMED and self.delivery is None:
            raise exceptions.InvalidValue("A confirmed sale needs a delivery date")

    @check(lambda s: s.lines)
    def each_product_once(self) -> None:
        seen: set[str] = set()
        for position, line in enumerate(self.lines):
            if line.product in seen:
                raise exceptions.InvalidValue(
                    f"{line.product} is already on the sale", ("lines", position, "product")
                )
            seen.add(line.product)
```

### A save refuses every broken rule at once

```python
repository = MemoryRepository()
broken = Sale(
    customer="acme",
    state=SaleState.CONFIRMED,
    lines=[SaleLine("desk", 1, Decimal("100")), SaleLine("desk", 0, Decimal("100"))],
)

try:
    repository.save(broken)
except exceptions.ChecksFailed as refused:
    assert [one.path for one in refused.failures] == [
        ("lines", 1, "qty"),
        ("delivery",),
        ("lines", 1, "product"),
    ]
else:
    raise AssertionError("the save let the broken sale through")
```

### Every write keeps the rules, or says it skips them

```python
from datetime import date

from sincpro_framework.ddd import Condition, Criteria
from sincpro_framework.exceptions import ProgrammingError

counter = Sale(customer="walk-in", lines=[SaleLine("chair", 2, Decimal("40"))])
repository.upsert(counter, on=("id",))  # computed and judged, as a save
assert repository.get(Sale, counter.id).total == Decimal("80")

try:
    repository.upsert(Sale(customer="walk-in", state=SaleState.CONFIRMED), on=("id",))
except exceptions.ChecksFailed as refused:
    assert [one.path for one in refused.failures] == [("delivery",)]
else:
    raise AssertionError("the upsert let the broken sale through")

try:
    repository.upsert(
        Sale(id=counter.id, state=SaleState.CONFIRMED, delivery=date(2026, 12, 1)),
        on=("id",),
        update=("state",),  # a conflict would keep the stored delivery
    )
except ProgrammingError as refused:
    assert "Sale.delivery_when_confirmed watches delivery" in str(refused)
else:
    raise AssertionError("the upsert judged a row it does not decide")

walk_in = Criteria(selection=Condition(field="customer", value="walk-in"))
try:
    repository.update_all(Sale, walk_in, {"state": SaleState.CONFIRMED})
except ProgrammingError as refused:
    assert "update_all of Sale cannot judge its rules" in str(refused)
else:
    raise AssertionError("update_all wrote past a check")
assert repository.update_all(Sale, walk_in, {"payment_term": "cash"}) == 1  # no rule reads it
```

### A form is warned of what its change reaches

```python
sale = Sale(customer="acme", lines=[SaleLine("desk", 2), SaleLine("chair", 0)])

with read_only() as warnings:
    recompute(sale, ["state", "lines.1.qty"])

assert [one.path for one in warnings] == [("lines", 1, "qty")]
```

A project does not write these two calls. [The operations of a record](../../application_components/records.md)
make them each time a form sends what changed.

### A value proposed while the form is typed

```python
sale = Sale(customer="acme", lines=[SaleLine("desk", 2), SaleLine("chair", 3)])

recompute(sale, ["customer", "lines.1.product"])
assert sale.payment_term == "30 days"
assert [line.price for line in sale.lines] == [Decimal("0"), Decimal("40")]

sale.payment_term = "60 days"  # typed over the proposal
repository.save(sale)
assert repository.get(Sale, sale.id).payment_term == "60 days"
```

### What needs something outside is a hook

```python
from sincpro_framework import BoundedContext
from sincpro_framework.context import ContextKey
from sincpro_framework.ddd.repositories import Hook, Hooks

sales = BoundedContext("sales", log_after_execution=False)


class CreditBook:
    def allows(self, customer: str, amount: Decimal) -> bool:
        return customer != "walk-in" or amount <= Decimal("500")


sales_hooks = Hooks(None)


@sales_hooks.on(Sale)
class CreditLimit(Hook):
    def before_save(self, sale: Sale) -> None:
        if not self.credit.allows(sale.customer, sale.total):  # a dependency of the bus
            raise exceptions.InvalidValue(
                f"{sale.customer} has no credit for {sale.total} "
                f"(asked by {self.context.get(ContextKey.USER_ID)})",
                ("customer",),
            )


sales.add_dependency("credit", CreditBook())
guarded = MemoryRepository(hooks=sales_hooks.inject(sales))

with sales.context({ContextKey.USER_ID: "ana"}):
    guarded.save(Sale(customer="walk-in", lines=[SaleLine("desk", 2, Decimal("100"))]))
    try:
        guarded.save(Sale(customer="walk-in", lines=[SaleLine("desk", 9, Decimal("100"))]))
    except exceptions.InvalidValue as refused:
        assert "no credit for 900" in str(refused) and "ana" in str(refused)
    else:
        raise AssertionError("the hook let the sale through")
```

### A module that extends the entity changes one rule

```python
@dataclass
class LenientSale(Sale):
    def delivery_when_confirmed(self) -> None:
        pass  # a counter sale has no delivery


repository.save(LenientSale(state=SaleState.CONFIRMED))
```

### An import skips the rules, out loud

```python
with sales.context({ContextKey.SKIP_CHECKS: "legacy import 2026-11", ContextKey.USER_ID: "ana"}):
    repository.save(Sale(state=SaleState.CONFIRMED, lines=[SaleLine("desk", 2, Decimal("10"))]))
```

A write by criteria is let through the same way:

```python
with sales.context(
    {ContextKey.SKIP_CHECKS: "delivery dates of the old system", ContextKey.USER_ID: "ana"}
):
    assert repository.update_all(Sale, walk_in, {"delivery": date(2026, 12, 1)}) == 1
```

### The rows stored before a rule existed

A rule added today finds rows written before it, and the next save of each one is refused. These are the ones
to fix first:

```python
from sincpro_framework.ddd import violations_of

found = violations_of(repository, Sale, Sale.delivery_when_confirmed)
assert [(one.message, one.path) for one in found] == [
    ("A confirmed sale needs a delivery date", ("delivery",))
]
```

That reads the records page by page. When the database has to answer by itself, to filter, count or group over
millions of rows, the same question is also a field that is computed and not stored:

```python
from sincpro_framework.ddd import computed


def lacks_delivery(order: "Order") -> bool:
    return order.state == SaleState.CONFIRMED and order.delivery is None


@dataclass
class Order(Entity):
    state: SaleState = SaleState.DRAFT
    delivery: date | None = None
    missing_delivery: bool = computed(
        sql=lambda t: (t.state == "confirmed") & t.delivery.is_(None),
        python=lacks_delivery,
        default=False,
        metadata={"label": {"default": "Missing delivery", "es": "Falta la entrega"}},
    )

    @check(lambda o: [o.delivery, o.state])
    def delivery_when_confirmed(self) -> None:
        if lacks_delivery(self):
            raise exceptions.InvalidValue("A confirmed order needs a delivery date")
```

## Reference

### What is declared

| Name | What it says |
|---|---|
| `@check(lambda s: [s.delivery, s.state])` | The method is a rule over those fields. It raises `InvalidValue(message)`, which marks the first of them |
| `InvalidValue(message, ("lines", 2, "price"))` | The same, marking a field of a line |
| `@compute(lambda s: s.total, depends=lambda s: [s.lines])` | The method answers the value of `total`, which is stored |
| `@compute(..., editable=True)` | It proposes the value when what it reads changes, and a save keeps what is there |
| `computed(sql=..., python=..., default=...)` | A field that is never stored: the database answers `sql`, a repository in memory answers `python`. `ComputedFieldsContract` is the test that both say the same |

### When each one runs

| What happens | What is computed | What is proposed | What is checked |
|---|---|---|---|
| `save` | Everything, the lines first | Nothing | Everything. What fails comes together in `ChecksFailed.failures` |
| A form sends a change | What the change reaches | What the change reaches | What the change reaches, as a warning |
| A form is opened | Everything | Nothing | Nothing: nobody changed anything yet |
| An import | Everything | Nothing | Everything, with one error for each cell |
| `upsert` | What its row decides alone | Nothing | What its row decides alone. If a rule needs more, the write is refused |
| `update_all`, `remove_all` | Nothing | Nothing | Nothing. If they reach a rule, the write is refused |
| A read | Nothing | Nothing | Nothing |

### For the rows that are already stored, and for exceptions

| Name | What it does |
|---|---|
| `violations_of(repository, Sale, Sale.delivery_when_confirmed, criteria=None)` | The stored records that break one rule: `record_id`, `message` and `path` |
| `ContextKey.SKIP_CHECKS` | The reason why this call writes without its checks. A save still computes. It is logged once per execution, with who asked |

## What it does not do

- **A check does not ask anybody.** It has the record and nothing else. If it needs a dependency, another
  aggregate or the user, it is a [hook](hooks.md).
- **It does not run when a field is assigned.** A record can be wrong between two assignments. The save is the
  boundary.
- **It does not judge what was not read.** If the lines were not loaded, a save cannot have changed them: the
  total keeps its value and the rule over the lines is not asked. If only a part of them was loaded, it is
  said in the log.
- **`SKIP_CHECKS` does not skip a hook.** A hook that has to be skipped reads the key itself.
- **It does not protect the database from others.** SQL by hand goes around it. What has to hold for every
  program is also a constraint of the table.

[Checks](../../../sincpro_framework/ddd/entity/checks.py) ·
[Computed values](../../../sincpro_framework/ddd/entity/computations.py) ·
[Tests](../../../tests/ddd/) · [Hooks](hooks.md) · [Domain model](../domain.md) ·
[The operations of a record](../../application_components/records.md)
