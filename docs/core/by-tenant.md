# Tenant-dependent domain values

A tenant-dependent value holds data whose resolution depends on the selected tenant. This serves attributes that vary with tenant, rather than changing who is authorized to access the entity.

## Model one record with several effective values

Two companies can use the same product and assign it different accounting values. Duplicating the entire product would give its shared attributes two owners. A tenant-dependent attribute preserves the shared identity while making the selected company part of value resolution. The caller still needs permission to access that product.

Compose the context that resolves the selection. Use explicit tenant access policy for authorization and row isolation. See [tenancy](../application_components/identity/tenancy.md).

## The concept, and why a value type

The industry usually models this as **company-dependent fields**: Odoo's `company_dependent=True`
stores one value per company for a single product, and ERP systems commonly keep per-company
accounting properties beside a shared master record. The alternatives are duplicating the record
per tenant (two owners of its shared attributes) or a side table joined on every read.

`ByTenant[T]` is a value type: every tenant's value of one field in one column, plus the default a
tenant without its own reads. `of(tenant)` answers the value for a tenant, and reads and writes in
a use case resolve against the tenant in play. It changes **what a value means** for a tenant; it
never decides **who may read** the record, which stays with [tenancy](../application_components/identity/tenancy.md)
and [record rules](persistence/access.md).

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### Declared on the entity, kept in one column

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

### Read and written in the tenant in play

```python
pen = Product(code="PEN", cost=ByTenant({"acme": Decimal("10.50")}, default=Decimal("9")))

with use_context().scoped({ContextKey.TENANT_ID: "acme"}):     # what an isolated use case runs in
    assert pen.cost.current == Decimal("10.50")
    pen.cost.set(Decimal("11"))                                 # acme's, nobody else's

with use_context().scoped({ContextKey.TENANT_ID: "globex"}):
    assert pen.cost.current == Decimal("9")                     # none of its own: the default

assert pen.cost.of("acme") == Decimal("11")
```

### What a use case answers, what a form sends

```python
class ResponseProduct(DataTransferObject):
    code: str
    cost: ByTenant[Decimal]


with use_context().scoped({ContextKey.TENANT_ID: "acme"}):
    answered = ResponseProduct(code=pen.code, cost=pen.cost).model_dump_json()

assert answered == '{"code":"PEN","cost":"11"}'               # acme's value, as one value
```
