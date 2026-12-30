# Extend an entity across modules

An extension adds behavior or stored fields to an entity owned elsewhere. Define the core model first, then let the extension declare its overlay and mapping. Preserve identity and the shared rules of the core when an extension is present.

## Why attach an extension?

A fiscal module may require an invoice attribute that installations in other jurisdictions never use. Putting it on every invoice makes every deployment depend on the fiscal vocabulary. An extension moves that dependency into module composition. Consumers that require the added field must check the contract of the installed composition.

Installed extensions change the returned types, the queryable fields and [what a client is published](#what-a-client-is-published). Test a core-only installation, the extended installation and combinations supported by the product. Compatibility belongs to both the core and the consuming module.

See the [fiscal module installation](fiscal-extension.md#installation) for an extension
that maps a dependent table and registers a relation on the core model.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### The core, written once

```python
from dataclasses import dataclass, field
from decimal import Decimal
from typing import ClassVar

from sqlalchemy import Column, ForeignKey, MetaData, Numeric, Table, Text
from sqlalchemy.orm import registry

from sincpro_framework.data_layer.orm import (
    Consolidated,
    Database,
    Orphans,
    Repository,
    TableRelation,
    map_aggregates,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.ddd import Condition, Criteria, Entity

tables = MetaData()
mapper_registry = registry(metadata=tables)


@dataclass
class Line(Entity):
    move_id: str = ""
    product: str = ""


@dataclass
class Move(Entity):
    CONTRACT: ClassVar[str] = "2.3"          # a major that breaks, a minor that adds

    number: str = ""
    total: Decimal = Decimal("0")
    lines: list[Line] = field(default_factory=list)


move_table = entity_table(
    "move", tables, Column("number", Text), Column("total", Numeric(12, 2), nullable=False)
)
line_table = entity_table(
    "move_line", tables, Column("move_id", Text, ForeignKey("move.id")), Column("product", Text)
)
map_aggregates(
    mapper_registry,
    {Move: move_table, Line: line_table},
    relations={
        Move: {"lines": TableRelation.foreign_key(Line, "move_id", orphans=Orphans.DELETE)}
    },
)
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

### What a client is published

The contract of the core entity has the fields of every installed extension from the start, each
with the class that adds it and allowed to be absent: a move that is not a delivery has no route.
Installing a module changes the entity's version, which every reading answers.

```python
from sincpro_framework.ddd.metamodel import contract_of

published = contract_of(Move)

assert published["properties"]["route"]["x-sincpro"]["owner"] == "MoveDelivery"
assert published["properties"]["route"]["anyOf"] == [{"type": "string"}, {"type": "null"}]
assert "route" not in published["required"]
```

A relation an extension installs is described on the extension, not on the core entity.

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
    lines: list[Line] = field(default_factory=list)


map_aggregates(mapper_registry, {MoveBoth: Consolidated(Move, MoveDelivery, MoveFiscal)})
store.save(MoveBoth(id="C", number="F-C", route="R9", cufd="X1", lines=[Line(product="pen")]))

both = store.get(MoveBoth, "C")

assert both is not None and (both.route, both.cufd) == ("R9", "X1")
```

### One record, whatever class it is read as

A move read as the core, as one of its extensions or as the consolidated class is the same record.
Its relations are the ones its core declares, plus the ones a module installs on its own extension;
a consolidated class has every one it declares a field for.

```python
with store.context() as unit:
    delivery = unit.get(MoveDelivery, "C")
    assert [one.product for one in delivery.lines] == ["pen"]
    delivery.lines = delivery.lines.append(Line(product="ink"))
    unit.save(delivery)

with store.context() as unit:
    assert sorted(one.product for one in unit.get(MoveBoth, "C").lines) == ["ink", "pen"]
```

A write by criteria sets the fields of every table the class has, and answers how many records it
changed:

```python
on_route = Criteria(selection=Condition(field="route", value="R9"))

assert store.update_all(MoveDelivery, on_route, {"route": "R1", "total": Decimal("5")}) == 1

both = store.get(MoveBoth, "C")
assert (both.route, both.total, both.cufd) == ("R1", Decimal("5"), "X1")
```

Removing it, whatever class it was read as, takes the rows and the parts every module has of it.
The core does not have to know which modules are installed:

```python
store.remove(store.get(Move, "C"))

assert [store.get(one, "C") for one in (Move, MoveDelivery, MoveFiscal, MoveBoth)] == [None] * 4
assert store.count(Line).value == 0
```

`remove_all` does the same with every record its filter matches: it removes the records, not one
module's data of them.

### A module takes up a record already stored

The core created the move, and a module works on it later. `extend` answers a stored record as the
class of the module: it gives the record the row it lacks, with the defaults of its fields, and the
move it answers is changed and saved as any other.

```python
with store.context() as unit:
    delivery = unit.extend(unit.get(Move, "A"), MoveDelivery)
    delivery.route = "R3"
    unit.save(delivery)

    fiscal = unit.extend(delivery, MoveFiscal)
    fiscal.cufd = "X2"
    unit.save(fiscal)

both = store.get(MoveBoth, "A")
assert (both.number, both.route, both.cufd) == ("F-A", "R3", "X2")
```

What the record held goes with it: the relations it read, the events it recorded and what was changed
on it, still to be saved. A record somebody saved since it was read is refused with
`StaleAggregate`, before any row is given.

A unit of work holds one object per record. While it holds the move as a `MoveFiscal`, reading it as
a `MoveDelivery` raises a `ProgrammingError` that says how to go on: `extend` again, or read a
consolidated class of both. A `MemoryRepository` holds a record as one class, so two modules on one
record are tested on a database.

An `Edit` of the core does the same by itself when its values name a field of a module, in one unit
of work with the save.

### A file of a module adds to what the core imported

A migration brings the moves first, then what each module adds to them. Both files name a move by
the same key — the other system's (`@key`), its `id` or its natural key — and it stays one move: the
second file takes it up. An `@key` belongs to the `origin` of its import: two files that name a move
by it say the same one, as these do with the default.

```python
from sincpro_framework import UseFramework
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import (
    external_key_table,
)
from sincpro_framework.ddd import EntityImports, ExternalKey, Import, ImportFormat, ResponseImport


class StockExternalKey(ExternalKey):
    """What another system calls a record of stock."""


keys_table = external_key_table("stock_external_key", tables)
map_aggregates(mapper_registry, {StockExternalKey: keys_table})
keys_table.create(database.engine)


class CommandImportMoves(Import[Move, ResponseImport]):
    format: ImportFormat = ImportFormat.CSV


class CommandImportDeliveries(Import[MoveDelivery, ResponseImport]):
    format: ImportFormat = ImportFormat.CSV


stock = UseFramework("stock", log_after_execution=False)
stock.add_dependency("repository", store)


@stock.feature([CommandImportMoves, CommandImportDeliveries])
class StockImports(EntityImports[Move]):
    external_keys = StockExternalKey


stock(CommandImportMoves(content=b"@key,number\nmove_1,F-101\nmove_2,F-102\n"), ResponseImport)
done = stock(CommandImportDeliveries(content=b"@key,route\nmove_1,R4\n"), ResponseImport)

assert (done.created, done.updated) == (0, 1)
on_route = Criteria(selection=Condition(field="route", value="R4"))
assert [one.number for one in store.search(MoveDelivery, on_route)] == ["F-101"]
```

The file of the core may bring the columns of the installed modules as well, by their name or their
label. A row that fills one is saved as the class that holds it; a blank cell asks for no record of
the module, and clears the field of a move that has one.

```python
sheet = b"@key,number,route,cufd\nmove_1,F-101,R5,\nmove_3,F-103,,X3\nmove_4,F-104,,\n"
done = stock(CommandImportMoves(content=sheet), ResponseImport)

assert (done.created, done.updated, done.ignored) == (2, 1, [])
numbers = ["F-101", "F-103", "F-104"]
named = Criteria(selection=Condition(field="number", operator="in", value=numbers))
assert {one.number: type(one).__name__ for one in store.search(Move, named)} == {
    "F-101": "MoveDelivery",
    "F-103": "MoveFiscal",
    "F-104": "Move",
}
```

What a file does not do:

- A move given the columns of two modules is refused at its cell when no class holds both, as an edit
  is. Write one file per module, or import a [consolidated class](#several-modules-one-record).
- The file of the core has no column for the lists of a module, nor for what a module adds to the lines
  of a move: they are answered as `ignored`. A file of that module brings them — `Import[LineLot]`,
  naming each line by its key.
- A delivery that a rule of its module leaves out for the caller is refused at its row, whichever file
  names it.

### Its history goes on

An event says the class its record was read as when it was recorded: `Move` before the module took
the move up, `MoveDelivery` after. It is one record all along, and its history is one too, whichever
of its classes is asked for.

```python
from sincpro_framework.data_layer.orm import map_events
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import event_table
from sincpro_framework.ddd import DomainEvent, history_of


@dataclass(kw_only=True)
class StockEvent(DomainEvent):
    name = "stock.v1.event"


@dataclass(kw_only=True)
class MoveConfirmed(StockEvent):
    name = "stock.move.v1.confirmed"
    by: str = ""


events_table = event_table("stock_event", tables)
map_events(mapper_registry, StockEvent, events_table)
events_table.create(database.engine)

move = Move(id="D", number="F-D")
move.record(MoveConfirmed(by="Ana"))
store.save(move)

with store.context() as unit:
    delivery = unit.extend(unit.get(Move, "D"), MoveDelivery)
    delivery.record(MoveConfirmed(by="Bea"))
    unit.save(delivery)

history = store.search(StockEvent, history_of(store.get(Move, "D")))

assert {one.by: one.entity_type for one in history} == {"Ana": "Move", "Bea": "MoveDelivery"}
```

What looks a record up by its class understands every class it is read as:

| Where the core says `Move` | What it takes |
|---|---|
| `DomainEvents[Move, …]`, `history_of(move)`, the timeline of an `EntityConversation[Move]` | The events recorded while the move was read as any of its classes |
| `PublishOnCommit(publisher, entities=[Move])` | What the class of a module records too |
| The `Get` of `Move`, given an `EntityRef` of a `MoveDelivery` | The move, when its context registers no `Get` of the module's class |
| The key another system gave a move (`@key`), in a file of any of its classes | The move, whichever class it was imported as |

A caller who may not read a field a module guards is not told how it changed, whichever class it
asks the history for: `DomainEvents` and the timeline leave it out. A field the event declares itself
is answered as it was recorded, and a search the project writes with `history_of` reads the events
whole. A criteria written by hand on `entity_type` compares the name it is given:
`entity_type = "Move"` finds the events recorded while no module had the move.

### What the module proves in its own CI

```python
from sincpro_framework.test_environment.unit.contracts.extension import ExtensionContract


class TestDeliveryExtension(ExtensionContract):
    entity = Move
    extension = MoveDelivery
    uses = ("number", "total")
    requires = "2.1"

    def make_store(self):
        return store
```
