# Tenant-dependent domain values

`ByTenant[T]` is one field with a value for each company. The product is one, with its code and its name,
and its cost is what each company paid. A use case reads and writes the value of the company it works for,
and never sees another's.

## The problem: the same product, twice

A group has three companies that sell the same products, and each buys them at its price. Copying the
product three times gives its name three owners, and soon three spellings. A table of costs joined to
each read works until a report forgets the join, or until a form of one company overwrites the cost of
another because the row was the wrong one.

## The engineering concept

- What a thing *is* and what it is *for each one* are two facts. ERPs call the second *company-dependent*
  data: SAP keeps the general data of a material apart from its data for each plant, and
  [Odoo](https://www.odoo.com/documentation/18.0/developer/reference/backend/orm.html) has
  `company_dependent=True`.
- Here it is a **value object** with the choice inside it, so nothing outside has to remember to choose.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| A record per company | `product.company_id` | Each one is free. What is common has no owner |
| A table beside it | `product_cost(product_id, company_id, cost)` | Clean, and has foreign keys. A join in every read, and a rule for the one that is missing |
| `company_dependent` of Odoo | One column of JSON per field, since version 18 | Transparent. The company is a global of the environment |
| Settings per company | A key for each company and product | Quick for three values. Nothing validates them |

## How Sincpro does it, and why

- **All the values in one column, and a default.** A company with none of its own reads the default. There
  is no join, and the record is read whole.
- **What is read is one value.** An answer has `"11"` and not a map of companies, and its schema is a
  decimal's. What a form sends changes the company's own.
- **Nobody sends another's.** The map is only read and written by the store. A caller that sends one is
  refused.
- **It is searched as any other field.** `cost > 10` filters and orders by the value of the company, in
  memory and in SQL.

```mermaid
flowchart LR
    Column["cost: {acme: 11, globex: 12, @default: 9}"] --> Product["product.cost"]
    Product -->|"tenant acme"| Eleven["11"]
    Product -->|"tenant initech"| Nine["9, the default"]
    Form["form of acme sends 13"] -->|sets acme's only| Product
```

## Executable example

### Declared on the entity, kept in one column

```python
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import Column, String
from sqlalchemy.orm import registry

from sincpro_framework import DataTransferObject
from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.data_layer.orm import Database, Repository, TypedJson, map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.ddd import ByTenant, Condition, Criteria, Entity, Operator


@dataclass
class Product(Entity):
    code: str = ""
    cost: ByTenant[Decimal] = field(default_factory=ByTenant[Decimal])


inventory = registry()
product_table = entity_table(
    "product",
    inventory.metadata,
    Column("code", String(20), nullable=False),
    Column("cost", TypedJson(ByTenant[Decimal]), nullable=False),   # every company's, one column
)
map_aggregates(inventory, {Product: product_table})
```

### Read and written for the company in play

```python
pen = Product(code="PEN", cost=ByTenant({"acme": Decimal("10.50")}, default=Decimal("9")))

with use_context().scoped({ContextKey.TENANT_ID: "acme"}):     # what an isolated use case runs in
    assert pen.cost.current == Decimal("10.50")
    pen.cost.set(Decimal("11"))                                 # acme's, nobody else's

with use_context().scoped({ContextKey.TENANT_ID: "globex"}):
    assert pen.cost.current == Decimal("9")                     # none of its own: the default

assert pen.cost.of("acme") == Decimal("11")
```

### What a use case answers

```python
class ResponseProduct(DataTransferObject):
    code: str
    cost: ByTenant[Decimal]


with use_context().scoped({ContextKey.TENANT_ID: "acme"}):
    answered = ResponseProduct(code=pen.code, cost=pen.cost).model_dump_json()

assert answered == '{"code":"PEN","cost":"11"}'
```

### Stored whole, and searched by its own value

```python
database = Database("sqlite://")
inventory.metadata.create_all(database.engine)
repository = Repository(database)
repository.save(pen)

expensive = Criteria(selection=Condition(field="cost", operator=Operator.GT, value="10"))
with use_context().scoped({ContextKey.TENANT_ID: "acme"}):
    assert [one.code for one in repository.fetch_all(Product, expensive)] == ["PEN"]      # 11
with use_context().scoped({ContextKey.TENANT_ID: "globex"}):
    assert list(repository.fetch_all(Product, expensive)) == []                           # 9
```

## Reference

| Written | What it does |
|---|---|
| `ByTenant[Decimal]` on a field, with `default_factory=ByTenant[Decimal]` | A value for each company |
| `ByTenant({"acme": …}, default=…)` | The values that are known, and what the others read |
| `.current` | The value of the company in play: `tenant_id` of the [context](context.md). With none, the default |
| `.of("globex")` | Another company's, for a report of the whole group |
| `.set(value, tenant=None)` | Its own. `None` takes it away, and the company reads the default again |
| `TypedJson(ByTenant[Decimal])` | Its column |

## What it does not do

- **It is not who may see the record.** That is [tenancy](../application_components/identity/tenancy.md) and
  the [rules of access](persistence/access.md). This is what the record says, once it can be read.
- **It keeps no history.** The cost of last year is another fact, with a date.
- **It is not for a whole record that differs.** With ten fields for each company, that is an entity of its
  own, with the product as a reference.
- **It adds nothing across companies.** A measure adds the value of the one in play.

[Implementation](../../sincpro_framework/ddd/by_tenant.py) · [Tests](../../tests/ddd/test_by_tenant.py) ·
[Domain model](domain.md) · [Tenancy](../application_components/identity/tenancy.md)
