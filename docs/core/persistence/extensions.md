# Extend an entity across modules

A module adds fields to an entity that belongs to somebody else, in another repository, without editing it. The
module writes a subclass and a table. From then on, what the owner wrote reads, filters, edits and imports the
new fields too.

## The problem: the field that only one customer needs

An accounting product has a `Move`. One customer distributes goods and needs the route of each one. Another
does not, and will never.

If the route goes in `Move`, every customer has a column that means nothing to them, and the next release of the
core has to know about distribution. If the module copies the core and changes it, the first update breaks it. If
the module keeps its routes in a table of its own, the list of moves of the core cannot show them, filter by them
or import them, so the module writes a second list, a second form and a second import.

## The engineering concept

- **The dependency has one direction.** The module knows the core. The core does not know that modules exist.
- **How a subclass is stored** has three known forms. In
  [a table for each class](https://martinfowler.com/eaaCatalog/classTableInheritance.html) the module has its own.
  In [one table for all](https://martinfowler.com/eaaCatalog/singleTableInheritance.html) it adds columns to the
  one of the core. In [a serialized column](https://martinfowler.com/eaaCatalog/serializedLOB.html) it writes a key
  in a field that was left for that.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| Editing the core | A branch for each customer | Quick the first time. Each release is a merge |
| [`_inherit`](https://www.odoo.com/documentation/18.0/developer/reference/backend/orm.html#inheritance-and-extension) (Odoo) | The class is assembled when the server starts, with what each module adds, in the same table | Everything sees the new field, screens included. No type checker can follow it, and who wins depends on the order of loading |
| [Multi-table inheritance](https://docs.djangoproject.com/en/stable/topics/db/models/#multi-table-inheritance) (Django) | A subclass, with its own table | Real classes. Reading the parent answers parents, and one has to ask each for its child |
| Fields that are data | A table of names and values, or a JSON | The customer adds them without a program. No types, no rules |
| A relation from the module to the core | One more table, with the id of the core | It costs nothing. The core's list, form and import do not know it |

## How Sincpro does it, and why

- **It is a subclass, written as any other.** `class MoveDelivery(Move)`. The editor and the type checker follow it.
  Nothing is generated and no class is changed while the program runs.
- **What an extension adds, the extension owns**: its table, its migrations and its release. Installing it does not
  touch the table of the core.
- **Reading the core answers each row as what it is.** `search(Move)` brings a `Move` and a `MoveDelivery` in the
  same page. It costs one more statement for each type that is found, and not a join for each module installed.
- **What the core wrote works with it.** Its `Get`, `Search`, `Edit` and `Import` take the new fields, and the
  contract that the client reads says whose each one is.
- **The module says what it needs of the core, and the program does not start without it.** `uses` names the fields
  that it reads and `requires` the contract it was written against. A field that was renamed is told there, and not
  the first time somebody opens a delivery.
- **Two modules that do not know each other can be in the same record.** The project that installs both declares a
  flat class with `Consolidated`.

```mermaid
flowchart BT
    subgraph Core["The core, in its repository"]
        Move["Move<br/>number, total, lines"]
        Operations["Get, Search, Edit, Import of Move"] --> Move
    end
    Delivery["MoveDelivery<br/>route<br/><i>distribution</i>"] -->|"extends"| Move
    Invoice["MoveInvoice<br/>invoice_number<br/><i>invoicing</i>"] -->|"extends"| Move
    Both["MoveBoth = Consolidated<br/><i>the project that installs both</i>"] --> Delivery
    Both --> Invoice
```

### Which of the four places

| Where the fields go | When | What it costs |
|---|---|---|
| A table of the module | Almost always | One more statement when a page has records of that type |
| Columns in the table of the core | A few fields that nearly every record has | A migration over a table of somebody else |
| A key of the JSON column | One or two values, with no migration | It has a type for the filters, and no rule of the table |
| An entity of its own, by an attribute | What is added is another thing, with its own life | It is read only by who asks for it, and no operation of the core edits it |

## Executable example

### The core, written once

```python
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import Column, ForeignKey, MetaData, Numeric, Table, Text
from sqlalchemy.orm import registry

from sincpro_framework.data_layer.orm import (
    Database,
    Orphans,
    Repository,
    TableRelation,
    map_aggregates,
    template_table,
)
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
    properties: dict[str, Any] = field(default_factory=dict)      # room for small additions


move_table = template_table.entity_table(
    "move",
    tables,
    Column("number", Text),
    Column("total", Numeric(12, 2), nullable=False),
    template_table.properties_column(),
)
line_table = template_table.entity_table(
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

Its operations, written before any module exists:

```python
from sincpro_framework import BoundedContext
from sincpro_framework.ddd import (
    Edit,
    EditAction,
    EntityEdits,
    Get,
    ResponseEdit,
    ResponsePaginatedQuery,
    ResponseRecord,
    Search,
    Sort,
)


class ResponseMove(ResponseRecord):
    move: Move


class ResponseMoves(ResponsePaginatedQuery):
    moves: list[Move]


class ResponseEditMove(ResponseEdit):
    move: Move


class QueryGetMove(Get[Move, ResponseMove]): ...


class QuerySearchMoves(Search[Move, ResponseMoves]): ...


class CommandEditMove(Edit[Move, ResponseEditMove]): ...


accounting = BoundedContext("accounting", log_after_execution=False)


@accounting.feature([QueryGetMove, QuerySearchMoves, CommandEditMove])
class MoveOperations(EntityEdits[Move]): ...
```

### A module adds a delivery, in a table of its own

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
    requires={Move: "2.1"},                   # what it was written against
    uses={Move: ("number", "total")},         # what it reads of the core
)

database = Database("sqlite://")
tables.create_all(database.engine)
store = Repository(database)
accounting.add_dependency("repository", store)
```

Reading the core answers each row as what it is:

```python
store.save(Move(id="A", number="F-A", total=Decimal("1")))
store.save(MoveDelivery(id="B", number="F-B", total=Decimal("2"), route="R7"))

found = {one.number: one for one in store.search(Move, Criteria())}

assert type(found["F-A"]) is Move
assert type(found["F-B"]) is MoveDelivery and found["F-B"].route == "R7"
```

### The core's operations know the new field

Nobody touched them. They read it, filter, order and group by it, and write it. A move that has no route is ordered
before the others, or after them in a descending order. An edit that names a field of a module makes the record one
of that module:

```python
got = accounting(QueryGetMove(id="B"), ResponseMove).model_dump(mode="json")["move"]
assert (got["number"], got["route"]) == ("F-B", "R7")

on_route = Criteria(selection=Condition(field="route", value="R7"))
answered = accounting(QuerySearchMoves(criteria=on_route), ResponseMoves)
assert [one.number for one in answered.moves] == ["F-B"]

by_route = Criteria(order=(Sort(field="route"),))
answered = accounting(QuerySearchMoves(criteria=by_route), ResponseMoves)
assert [one.number for one in answered.moves] == ["F-A", "F-B"]

typed = {"number": "F-N", "route": "R1"}
accounting(CommandEditMove(id="N", values=typed, action=EditAction.SAVE), ResponseEditMove)
assert type(store.get(Move, "N")) is MoveDelivery
```

### The other three places where a module may put its fields

**Columns in the table of the core**, when there are few and nearly every record has them:

```python
@dataclass
class MoveZone(Move):
    zone: str | None = None


move_table.append_column(Column("zone", Text))          # what the migration of the module adds
map_aggregates(mapper_registry, {MoveZone: move_table})
```

**A key of the JSON column** that the core left for it, when there is no migration to run:

```python
priority = template_table.slot_field(move_table, "priority", template_table.SlotType.INTEGER)
map_aggregates(mapper_registry, {}, properties={Move: {"priority": priority}})
```

**An entity of its own, reached by an attribute**, when what is added is another thing with its own life. It is
read only by who asks for it:

```python
@dataclass
class MoveInsurance:                          # not an Entity: id, dates and version are the move's
    id: str = ""
    policy: str = ""


insurance_table = Table(
    "move_insurance",
    tables,
    Column("id", Text, ForeignKey("move.id", ondelete="CASCADE"), primary_key=True),
    Column("policy", Text),
)
map_aggregates(
    mapper_registry,
    {MoveInsurance: insurance_table},
    relations={
        Move: {
            "insurance": TableRelation.foreign_key(
                MoveInsurance, parent_field="id", related_field="id", many=False
            )
        }
    },
)
```

The three are filtered as any field of the core:

```python
from sincpro_framework.ddd.criteria import Specification

installed = Database("sqlite://")
tables.create_all(installed.engine)
every_module = Repository(installed)
every_module.save(Move(id="A", number="F-A", properties={"priority": 3}))
every_module.save(MoveZone(id="D", number="F-D", zone="Z1"))
every_module.save(MoveInsurance(id="A", policy="P-100"))


def numbers(name: str, value: object) -> list[str]:
    asked = Criteria(selection=Condition(field=name, value=value))
    return [one.number for one in every_module.search(Move, asked)]


assert (numbers("zone", "Z1"), numbers("priority", 3)) == (["F-D"], ["F-A"])

with_insurance = Criteria(
    selection=Condition(field="id", value="A"),
    specification=Specification({"number": Criteria(), "insurance": Criteria()}),
)
[insured] = every_module.search(Move, with_insurance)
assert insured.insurance.policy == "P-100"
```

### Several modules, one record

Two modules extend the same move and do not know each other. The project that installs both declares a flat
class of all of them:

```python
from sincpro_framework.data_layer.orm import Consolidated


@dataclass
class MoveInvoice(Move):
    invoice_number: str = ""


invoice_table = Table(
    "move_invoice",
    tables,
    Column("id", Text, ForeignKey("move.id"), primary_key=True),
    Column("invoice_number", Text),
)
map_aggregates(mapper_registry, {MoveInvoice: invoice_table})


@dataclass
class MoveBoth(Entity):
    number: str = ""
    total: Decimal = Decimal("0")
    route: str = ""
    invoice_number: str = ""
    lines: list[Line] = field(default_factory=list)


map_aggregates(mapper_registry, {MoveBoth: Consolidated(Move, MoveDelivery, MoveInvoice)})

database = Database("sqlite://")
tables.create_all(database.engine)
store = Repository(database)
store.save(
    MoveBoth(id="C", number="F-C", route="R9", invoice_number="I-1", lines=[Line(product="pen")])
)

both = store.get(MoveBoth, "C")
assert both is not None and (both.route, both.invoice_number) == ("R9", "I-1")
```

### One record, whatever class it is read as

A move read as the core, as one of its extensions or as the consolidated class is the same record.
Its relations are the ones its core declares, plus the ones a module installs on its own extension.
A consolidated class has every one it declares a field for.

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
assert (both.route, both.total, both.invoice_number) == ("R1", Decimal("5"), "I-1")
```

Removing it, whatever class it was read as, takes the rows and the parts every module has of it.
The core does not have to know which modules are installed:

```python
store.remove(store.get(Move, "C"))

assert [store.get(one, "C") for one in (Move, MoveDelivery, MoveInvoice, MoveBoth)] == [None] * 4
assert store.count(Line).value == 0
```

`remove_all` does the same with every record its filter matches: it removes the records, not one
module's data of them.

### A module takes up a record already stored

The core created the move, and a module works on it later. `extend` answers a stored record as the
class of the module: it gives the record the row it lacks, with the defaults of its fields, and the
move it answers is changed and saved as any other.

```python
store.save(Move(id="A", number="F-A"))

with store.context() as unit:
    delivery = unit.extend(unit.get(Move, "A"), MoveDelivery)
    delivery.route = "R3"
    unit.save(delivery)

    invoiced = unit.extend(delivery, MoveInvoice)
    invoiced.invoice_number = "I-2"
    unit.save(invoiced)

both = store.get(MoveBoth, "A")
assert (both.number, both.route, both.invoice_number) == ("F-A", "R3", "I-2")
```

What the record held goes with it: the relations it read, the events it recorded and what was changed
on it, still to be saved. A record somebody saved since it was read is refused with
`StaleAggregate`, before any row is given.

A unit of work holds one object per record. While it holds the move as a `MoveInvoice`, reading it as
a `MoveDelivery` raises a `ProgrammingError` that says how to go on: `extend` again, or read a
consolidated class of both. A `MemoryRepository` holds a record as one class, so two modules on one
record are tested on a database.

An `Edit` of the core does the same by itself when its values name a field of a module, in one unit
of work with the save. When they name fields of two modules that no class holds together, it is refused.

### A file of a module adds to what the core imported

A migration brings the moves first, then what each module adds to them. Both files name a move by
the same key — the other system's (`@key`), its `id` or its natural key — and it stays one move: the
second file takes it up. An `@key` belongs to the `origin` of its import: two files that name a move
by it say the same one, as these do with the default.

```python
from sincpro_framework.ddd import EntityImports, ExternalKey, Import, ImportFormat, ResponseImport


class StockExternalKey(ExternalKey):
    """What another system calls a record of stock."""


keys_table = template_table.external_key_table("stock_external_key", tables)
map_aggregates(mapper_registry, {StockExternalKey: keys_table})
keys_table.create(database.engine)


class CommandImportMoves(Import[Move, ResponseImport]):
    format: ImportFormat = ImportFormat.CSV


class CommandImportDeliveries(Import[MoveDelivery, ResponseImport]):
    format: ImportFormat = ImportFormat.CSV


stock = BoundedContext("stock", log_after_execution=False)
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
label. A row that fills one is saved as the class that holds it. A blank cell asks for no record of
the module, and clears the field of a move that has one.

```python
from sincpro_framework.ddd import Operator

sheet = b"@key,number,route,invoice_number\nmove_1,F-101,R5,\nmove_3,F-103,,I-3\nmove_4,F-104,,\n"
done = stock(CommandImportMoves(content=sheet), ResponseImport)

assert (done.created, done.updated, done.ignored) == (2, 1, [])
wanted = Condition(field="number", operator=Operator.IN, value=["F-101", "F-103", "F-104"])
assert {one.number: type(one).__name__ for one in store.search(Move, Criteria(selection=wanted))} == {
    "F-101": "MoveDelivery",
    "F-103": "MoveInvoice",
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
from sincpro_framework.ddd import DomainEvent, history_of


@dataclass(kw_only=True)
class StockEvent(DomainEvent):
    name = "stock.v1.event"


@dataclass(kw_only=True)
class MoveConfirmed(StockEvent):
    name = "stock.move.v1.confirmed"
    by: str = ""


events_table = template_table.event_table("stock_event", tables)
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

An answer writes the fields of a module beside the ones of the core. A core whose clients want to see whose
each one is answers them under the name of the module:

```python
def answered(identity: str) -> dict[str, Any]:
    asked = Criteria(selection=Condition(field="id", value=identity))
    page = ResponseMoves.of(store.search(Move, asked), asked)
    move = page.model_dump(mode="json")["moves"][0]
    return {name: move[name] for name in ("number", "route", "delivery") if name in move}


assert answered("D") == {"number": "F-D", "route": ""}

map_aggregates(mapper_registry, {}, delegated=[Move])
assert answered("D") == {"number": "F-D", "delivery": {"route": ""}}
```

### What the module proves in its own CI

```python
from sincpro_framework.test_environment.unit import ExtensionContract


class TestDeliveryExtension(ExtensionContract):
    entity = Move
    extension = MoveDelivery
    uses = ("number", "total")
    requires = "2.1"

    def make_store(self):
        return store
```

## Reference

### What `map_aggregates` accepts of a module

| Parameter | What it does |
|---|---|
| `{MoveDelivery: delivery_table}` | An extension, in a table whose `id` is the one of the core |
| `{MoveZone: move_table}` | An extension, with columns in the table of the core. A record has it when one of them has a value |
| `{MoveBoth: Consolidated(Move, MoveDelivery, MoveInvoice)}` | One flat class of several, which is read with a join and saved in each table |
| `requires={Move: "2.1"}` | The program starts if the `CONTRACT` of the core is `2.1` or a later one with the same major |
| `uses={Move: ("total",)}` | The program starts if the core still has those fields |
| `overlay={Move: {"total": {"readonly": True}}}` | How the module shows a field of the core: `label`, `help`, `readonly`, `required`. The field is still of the core |
| `relations={MoveDelivery: {...}}` | Relations of the extension, besides the ones of the core |
| `properties={Move: {"priority": slot_field(...)}}` | A key of the JSON column as a field |
| `delegated=[Move]` | The answers write what a module adds under its name: `"delivery": {"route": ...}` |
| `strict=[Move]` | Reading the core answers only the core |

### What a core can leave ready

| In the core | What it gives to its modules |
|---|---|
| `CONTRACT: ClassVar[str] = "2.3"` | A number to depend on: the major changes when something breaks, the minor when something is added |
| `template_table.properties_column()` | A place for small additions with no migration |
| `Column("extension_type", Text)` in its table | The type of each row is stored and not worked out, so the cost of reading does not depend on how many modules there are. `repository.reclassify(Move)` writes it on the rows that were there |

### The repository and the tests

| Name | What it does |
|---|---|
| `unit.extend(move, MoveDelivery)` | The stored record, as the class of a module |
| `ExtensionContract` | The tests that a module runs in its CI, against the release of the core where it will be installed |

## What it does not do

- **It is not the fastest way to a report.** A filter or an order of the core by a field of a module looks it up record
  by record. A report over millions of rows reads the consolidated class, which is a join.
- **It does not take away what one module has of a record.** Removing it removes the record, with what every module
  has of it.
- **`upsert` does not write a record of several tables.** `save` does.
- **It is not for what has a life of its own.** Distribution, with its routes, its vehicles and its rules, is another
  bounded context, and the move is reached from there by [reference](../references.md#references-to-records).

[Which class adds which field](../../../sincpro_framework/ddd/entity/extensions.py) ·
[How it is mapped](../../../sincpro_framework/data_layer/orm/sqlalchemy/services/extension_mapping.py) ·
[Tests](../../../tests/data_layer/orm/test_extending_an_entity.py) · [Persistence](README.md)
