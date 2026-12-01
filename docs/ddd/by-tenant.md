# A value per tenant — `ByTenant`

One record, each company its own value: a product's cost, the account an invoice posts to, the
warehouse an order ships from. What Odoo calls *company-dependent*. The field is declared once;
each tenant reads and writes its own value, the default where it has none; nobody reads another
company's.

Every block on this page runs, in order, in `tests/docs/test_persistence_guide.py`.

## Declared on the entity, kept in one column

```python
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import Column, String
from sqlalchemy.orm import registry

from sincpro_framework import DataTransferObject
from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.data_layer.orm import TypedJson, map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.ddd import ByTenant, Entity


@dataclass
class Product(Entity):
    code: str = ""
    cost: ByTenant[Decimal] = field(default_factory=ByTenant[Decimal])


inventory = registry()
product_table = entity_table(
    "product",
    inventory.metadata,
    Column("code", String(20), nullable=False),
    Column("cost", TypedJson(ByTenant[Decimal]), nullable=False),   # every tenant's, one column
)
map_aggregates(inventory, {Product: product_table})
```

The column keeps every tenant's value and the default:
`{"acme": "10.50", "globex": "12", "@default": "9"}` — `jsonb` on Postgres.

## Read and written in the tenant in play

```python
pen = Product(code="PEN", cost=ByTenant({"acme": Decimal("10.50")}, default=Decimal("9")))

with use_context().scoped({ContextKey.TENANT_ID: "acme"}):     # what an isolated use case runs in
    assert pen.cost.current == Decimal("10.50")
    pen.cost.set(Decimal("11"))                                 # acme's, nobody else's

with use_context().scoped({ContextKey.TENANT_ID: "globex"}):
    assert pen.cost.current == Decimal("9")                     # none of its own: the default

assert pen.cost.of("acme") == Decimal("11")
```

The tenant in play is the execution's active one: inside a use case declared
`@tenancy.isolated`, its tenant; `self.tenancy.with_tenant(...)` to work in another;
`set(value, tenant="acme")` names one. With no tenant in play, `current` reads the default and
`set` writes it — a service of one company edits the default as any value. A value changed in
place is written by the next save, as any value inside a `TypedJson` column.

## What a use case answers, what a form sends

```python
class ResponseProduct(DataTransferObject):
    code: str
    cost: ByTenant[Decimal]


with use_context().scoped({ContextKey.TENANT_ID: "acme"}):
    answered = ResponseProduct(code=pen.code, cost=pen.cost).model_dump_json()

assert answered == '{"code":"PEN","cost":"11"}'               # acme's value, as one value
```

- **An answer carries the tenant in play's value**, as the field's type — never the map, never
  another company's, whatever the caller selected. Its JSON schema is the value's.
- **A caller sends one value, never the map.** A request — a DTO with a `ByTenant` field, a
  form — is read as the tenant in play's value; the map sent instead is refused. Only a store
  reads it whole (`STORED` in the validation context, as `TypedJson` passes it).
- **A form's value sets the tenant in play's alone.** `Edit` with `{"cost": "12"}` in acme
  changes acme's; globex's and the default stay as they were.
- **The metamodel describes it as its value** — `number` here, exact —, with the `by_tenant`
  widget: a screen edits it as a number and may say it is the company's.

## Filtered and ordered by the tenant in play's value

`Condition(field="cost", operator=Operator.GT, value=10)` reads acme's value in acme — the
default where it has none — in memory and in SQL alike: SQLite, Postgres and DuckDB answer
`coalesce(CAST(cost ->> 'acme' AS NUMERIC(38, 10)), CAST(cost ->> '@default' AS NUMERIC(38, 10)))`.
A list is ordered and paged by it, a tenant with no value and no default first ascending. It is
never grouped nor summed: a total over every company's cost says nothing. A date per tenant is
shown, not filtered nor ordered: no cast reads it as a date on every engine. `pluck` and the
measures read the tenant in play's value too, in memory as in SQL.
