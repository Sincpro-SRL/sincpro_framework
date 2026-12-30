# Work through a mapped entity extension

Run this example to see a base aggregate and a module that installs an extension through the framework's mapping. Inspect the resulting entity and queries at the same boundary where ordinary callers would see them.

See [extension contracts](extensions.md) for ownership, composition and compatibility requirements.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### The base, written once

```python
import json
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import Column, ForeignKey, MetaData, Numeric, Table, Text
from sqlalchemy.orm import registry

from sincpro_framework import UseFramework
from sincpro_framework.context import InMemoryContexts
from sincpro_framework.data_layer.orm import (
    Consolidated,
    Database,
    TableRelation,
    Repository,
    map_aggregates,
    template_table,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.data_layer.orm.sqlalchemy.services.model_introspection import ModelIntrospection
from sincpro_framework.ddd import (
    Condition,
    Criteria,
    Entity,
    Get,
    ResponsePaginatedQuery,
    ResponseRecord,
    Search,
)
from sincpro_framework.ddd.criteria import Specification
from sincpro_framework.ddd.editing.edits import Edit, EditAction, EntityEdits, ResponseEdit

tables = MetaData()
mapper_registry = registry(metadata=tables)


@dataclass
class Move(Entity):
    CONTRACT: ClassVar[str] = "2.3"  # a major that breaks, a minor that adds
    number: str = ""
    total: Decimal = Decimal("0")
    properties: dict[str, Any] = field(default_factory=dict)  # the JSON slot


move_table = entity_table(
    "move",
    tables,
    template_table.properties_column(),
    Column("number", Text),
    Column("total", Numeric(12, 2), nullable=False),
    Column("extension_type", Text),  # the core stores the type of its rows
)
map_aggregates(mapper_registry, {Move: move_table})
```

### Distribution: a chain, a table per level

```python
@dataclass
class MoveDelivery(Move):
    route: str = ""


@dataclass
class MoveTracking(MoveDelivery):
    carrier: str = ""


delivery_table = Table(
    "move_delivery",
    tables,
    Column("id", Text, ForeignKey("move.id"), primary_key=True),
    Column("route", Text),
)
tracking_table = Table(
    "move_tracking",
    tables,
    Column("id", Text, ForeignKey("move_delivery.id"), primary_key=True),
    Column("carrier", Text),
)
map_aggregates(
    mapper_registry,
    {MoveDelivery: delivery_table},
    requires={Move: "2.1"},
    uses={Move: ("number", "total")},
)
map_aggregates(mapper_registry, {MoveTracking: tracking_table})
```

### Zones: columns in the core's own table

```python
@dataclass
class MoveZone(Move):
    zone: str | None = None


move_table.append_column(Column("zone", Text))  # what the module's migration adds
map_aggregates(mapper_registry, {MoveZone: move_table})
```

### Labels: a key of the JSON slot as a field

```python
map_aggregates(
    mapper_registry,
    {},
    properties={
        Move: {
            "priority": template_table.slot_field(
                move_table, "priority", template_table.SlotType.INTEGER
            )
        }
    },
)
```

### Fiscal: a separate entity, reached by an attribute

```python
@dataclass
class MoveFiscal:
    id: str = ""
    cufd: str = ""


fiscal_table = Table(
    "move_fiscal",
    tables,
    Column("id", Text, ForeignKey("move.id", ondelete="CASCADE"), primary_key=True),
    Column("cufd", Text),
)
map_aggregates(
    mapper_registry,
    {MoveFiscal: fiscal_table},
    relations={
        Move: {
            "fiscal": TableRelation.foreign_key(
                MoveFiscal, parent_field="id", related_field="id", many=False
            )
        }
    },
)
```

### Invoicing: a sibling of distribution

```python
@dataclass
class MoveInvoice(Move):
    cufd: str = ""


invoice_table = Table(
    "move_invoice",
    tables,
    Column("id", Text, ForeignKey("move.id"), primary_key=True),
    Column("cufd", Text),
)
map_aggregates(mapper_registry, {MoveInvoice: invoice_table})
```

### The data

```python
database = Database("sqlite://")
tables.create_all(database.engine)
store = Repository(database)

store.save(Move(id="A", number="F-A", total=Decimal("1"), properties={"priority": 3}))
store.save(MoveDelivery(id="B", number="F-B", total=Decimal("2"), route="R7"))
store.save(MoveTracking(id="C", number="F-C", total=Decimal("3"), route="R7", carrier="DHL"))
store.save(MoveZone(id="D", number="F-D", total=Decimal("4"), zone="Z1"))
store.save(MoveFiscal(id="A", cufd="CUFD-A"))
```

### Reading the base answers each row as what it is

```python
types = {one.id: type(one).__name__ for one in store.search(Move, Criteria())}

assert types == {
    "A": "Move",
    "B": "MoveDelivery",
    "C": "MoveTracking",
    "D": "MoveZone",
}
```

```python
class ResponseMoves(ResponsePaginatedQuery):
    moves: list[Move]


def shown(criteria: Criteria | None = None) -> dict[str, dict]:
    criteria = criteria or Criteria()
    answer = ResponseMoves.of(store.search(Move, criteria), criteria)
    return {
        one["id"]: {
            name: value
            for name, value in one.items()
            if name not in ("created_at", "updated_at", "version", "properties")
        }
        for one in answer.model_dump(mode="json")["moves"]
    }


flat = shown()
assert flat["A"] == {"id": "A", "number": "F-A", "total": "1.00"}
assert flat["C"] == {
    "id": "C", "number": "F-C", "total": "3.00", "route": "R7", "carrier": "DHL",
}
assert flat["D"]["zone"] == "Z1"

schema = ResponseMoves.model_json_schema(mode="serialization")
assert {"route", "carrier", "zone", "cufd"} <= set(
    schema["properties"]["moves"]["items"]["properties"]
)
```

### Filtering the base by fields it never had

```python
def ids(field_name: str, value: object) -> list[str]:
    found = store.search(Move, Criteria(selection=Condition(field=field_name, value=value)))
    assert not found.dropped
    return sorted(one.id for one in found)


assert ids("route", "R7") == ["B", "C"]      # a table of its own
assert ids("zone", "Z1") == ["D"]            # the core's own table
assert ids("priority", 3) == ["A"]           # a key of the JSON slot
```

```python
owners = {name: one.owner for name, one in ModelIntrospection.describe(Move).fields.items()}

assert owners["number"] is None
assert (owners["route"], owners["carrier"], owners["zone"]) == (
    "MoveDelivery", "MoveTracking", "MoveZone",
)
```

### The separate entity comes when the specification names it

```python
named = Specification({"number": Criteria(), "fiscal": Criteria()})

assert shown(Criteria(specification=named))["A"] == {
    "id": "A", "number": "F-A", "fiscal": {"id": "A", "cufd": "CUFD-A"},
}
```

### The base's own commands, written before any module

```python
class ResponseMove(ResponseRecord):
    move: Move


class ResponseEditMove(ResponseEdit):
    move: Move


class QueryGetMove(Get[Move, ResponseMove]):
    pass


class QuerySearchMoves(Search[Move, ResponseMoves]):
    pass


class CommandEditMove(Edit[Move, ResponseEditMove]):
    pass


bus = UseFramework("accounting", log_after_execution=False)
bus.add_dependency("repository", store)
bus.store_context_in(InMemoryContexts())


@bus.feature([QueryGetMove, QuerySearchMoves, CommandEditMove])
class MoveForms(EntityEdits[Move]):
    pass


got = bus(QueryGetMove(id="C"), ResponseMove).model_dump(mode="json")["move"]
assert (got["route"], got["carrier"]) == ("R7", "DHL")

with bus.context({"user_id": "u1"}):
    # a new record whose values carry fields of a module is created as that module's class
    bus(
        CommandEditMove(
            id="N",
            values={"number": "F-N", "route": "R1", "carrier": "UPS"},
            action=EditAction.SAVE,
        ),
        ResponseEditMove,
    )
    assert type(store.get(Move, "N")).__name__ == "MoveTracking"

    # a stored record is given the module's rows when an edit names its fields
    bus(CommandEditMove(id="A", values={"route": "R5"}, action=EditAction.SAVE), ResponseEditMove)
    assert type(store.get(Move, "A")).__name__ == "MoveDelivery"

    # a column the module stores in the core's own table
    bus(CommandEditMove(id="D", values={"zone": "Z9"}, action=EditAction.SAVE), ResponseEditMove)
    assert store.get(MoveZone, "D").zone == "Z9"  # type: ignore[union-attr]
```

```python
from sincpro_framework import exceptions

with bus.context({"user_id": "u1"}):
    try:
        bus(
            CommandEditMove(
                id="X", values={"route": "R", "cufd": "C"}, action=EditAction.SAVE
            ),
            ResponseEditMove,
        )
    except exceptions.ClientError as refused:
        assert "no one class holds" in str(refused)
    else:
        raise AssertionError("siblings were taken as one class")
```

### Siblings as one flat record

```python
@dataclass
class MoveAll(Entity):
    number: str = ""
    total: Decimal = Decimal("0")
    route: str = ""
    cufd: str = ""


map_aggregates(mapper_registry, {MoveAll: Consolidated(Move, MoveDelivery, MoveInvoice)})
store.save(MoveAll(id="Z", number="F-Z", route="R2", cufd="CF"))

whole = store.get(MoveAll, "Z")

assert whole is not None and (whole.route, whole.cufd) == ("R2", "CF")
assert type(store.get(Move, "Z")).__name__ == "MoveDelivery"  # the base answers one of them
```

### The same answer, grouped by module

```python
map_aggregates(mapper_registry, {}, delegated=[Move])

grouped = shown()

assert grouped["C"] == {
    "id": "C", "number": "F-C", "total": "3.00",
    "delivery": {"route": "R7"}, "tracking": {"carrier": "DHL"},
    "zone": None, "invoice": None,
}
assert grouped["D"]["zone"] == {"zone": "Z9"} and grouped["D"]["delivery"] is None
```

### What each module proves in its own CI

```python
from sincpro_framework.test_environment.unit.contracts.extension import ExtensionContract


class TestDistribution(ExtensionContract):
    entity = Move
    extension = MoveDelivery
    uses = ("number", "total")
    requires = "2.1"

    def make_store(self):
        return store
```
