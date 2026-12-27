# Repository rules

Rules on persistence operations let a context define constraints or transformations at its data boundary. Give the rule the context needed to make its decision and verify what happens when a batch contains an item it cannot accept.

## Which writers must obey this rule?

An import and an interactive edit can reach the same repository by different Features. A rule at their shared write boundary can protect both. A separate SQL client bypasses that boundary. If it must also obey a uniqueness invariant, enforce the invariant in the database and translate the resulting failure for callers.

Keep rule diagnostics actionable. A repository-local rule applies to the writes routed through that repository. It is a separate mechanism from a database constraint that protects all writers.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### The sale order

```python
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum

from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Entity, check, compute, read_only, recompute
from sincpro_framework.ddd import exceptions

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

### Checks and hooks

```python
from sincpro_framework import UseFramework
from sincpro_framework.context import ContextKey
from sincpro_framework.ddd.repositories import Hook, Hooks

sales = UseFramework("sales", log_after_execution=False)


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

### A subclass, a module that extends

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

```python
with sales.context(
    {ContextKey.SKIP_CHECKS: "delivery dates of the old system", ContextKey.USER_ID: "ana"}
):
    assert repository.update_all(Sale, walk_in, {"delivery": date(2026, 12, 1)}) == 1
```

### The rows stored before a rule existed

```python
from sincpro_framework.ddd import violations_of

found = violations_of(repository, Sale, Sale.delivery_when_confirmed)
assert [(one.message, one.path) for one in found] == [
    ("A confirmed sale needs a delivery date", ("delivery",))
]
```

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
