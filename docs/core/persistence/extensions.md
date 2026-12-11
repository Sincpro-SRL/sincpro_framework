# Extend an entity across modules

An extension adds behavior or stored fields to an entity owned elsewhere. Define the core model first, then let the extension declare its overlay and mapping. Preserve identity and the shared rules of the core when an extension is present.

## Why attach an extension?

A fiscal module may require an invoice attribute that installations in other jurisdictions never use. Putting it on every invoice makes every deployment depend on the fiscal vocabulary. An extension moves that dependency into module composition. Consumers that require the added field must check the contract of the installed composition.

Track how installed extensions influence returned types, queryable fields and generated schema. Test a core-only installation, the extended installation and combinations supported by the product. Compatibility belongs to both the core and the consuming module.

See the [fiscal module installation](fiscal-extension.md#installation) for an extension
that maps a dependent table and registers a relation on the core model.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### The core, written once

```python
from dataclasses import dataclass
from decimal import Decimal
from typing import ClassVar

from sqlalchemy import Column, ForeignKey, MetaData, Numeric, Table, Text
from sqlalchemy.orm import registry

from sincpro_framework.data_layer.orm import Consolidated, Database, Repository, map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.ddd import Condition, Criteria, Entity

tables = MetaData()
mapper_registry = registry(metadata=tables)


@dataclass
class Move(Entity):
    CONTRACT: ClassVar[str] = "2.3"          # a major that breaks, a minor that adds

    number: str = ""
    total: Decimal = Decimal("0")


move_table = entity_table(
    "move", tables, Column("number", Text), Column("total", Numeric(12, 2), nullable=False)
)
map_aggregates(mapper_registry, {Move: move_table})
```

### A module adds a delivery

```python
@dataclass
class MoveDelivery(Move):
    route: str = ""


delivery_table = Table(
    "move_delivery",
    tables,
    Column("id", Text, ForeignKey("move.id"), primary_key=True),
    Column("route", Text),
)
map_aggregates(
    mapper_registry,
    {MoveDelivery: delivery_table},
    requires={Move: "2.1"},
    uses={Move: ("number", "total")},
)

database = Database("sqlite://")
tables.create_all(database.engine)
store = Repository(database)
```

### Reading answers each row as what it is

```python
store.save(Move(id="A", number="F-A", total=Decimal("1")))
store.save(MoveDelivery(id="B", number="F-B", total=Decimal("2"), route="R7"))

found = {one.number: one for one in store.search(Move, Criteria())}

assert type(found["F-A"]) is Move
assert type(found["F-B"]) is MoveDelivery and found["F-B"].route == "R7"
```

### The same answer, nested

```python
from sincpro_framework.ddd import ResponsePaginatedQuery


class ResponseMoves(ResponsePaginatedQuery):
    moves: list[Move]


def written(delegated: bool):
    if delegated:
        map_aggregates(mapper_registry, {}, delegated=[Move])
    page = store.search(Move, Criteria(selection=Condition(field="id", value="B")))
    answer = ResponseMoves.of(page, Criteria()).model_dump(mode="json")["moves"][0]
    return {name: answer[name] for name in ("number", "route", "delivery") if name in answer}


assert written(delegated=False) == {"number": "F-B", "route": "R7"}
assert written(delegated=True) == {"number": "F-B", "delivery": {"route": "R7"}}
```

### Filtering by what the extension adds

```python
found = store.search(Move, Criteria(selection=Condition(field="route", value="R7")))

assert [one.number for one in found] == ["F-B"]
```

### Several modules, one record

```python
@dataclass
class MoveFiscal(Move):
    cufd: str = ""


fiscal_table = Table(
    "move_fiscal",
    tables,
    Column("id", Text, ForeignKey("move.id"), primary_key=True),
    Column("cufd", Text),
)
map_aggregates(mapper_registry, {MoveFiscal: fiscal_table})
fiscal_table.create(database.engine)


@dataclass
class MoveBoth(Entity):
    number: str = ""
    total: Decimal = Decimal("0")
    route: str = ""
    cufd: str = ""


map_aggregates(mapper_registry, {MoveBoth: Consolidated(Move, MoveDelivery, MoveFiscal)})
store.save(MoveBoth(id="C", number="F-C", route="R9", cufd="X1"))

both = store.get(MoveBoth, "C")

assert both is not None and (both.route, both.cufd) == ("R9", "X1")
```

### What the module proves in its own CI

```python
from sincpro_framework.runtime.testing.contracts.extension import ExtensionContract


class TestDeliveryExtension(ExtensionContract):
    entity = Move
    extension = MoveDelivery
    uses = ("number", "total")
    requires = "2.1"

    def make_store(self):
        return store
```
