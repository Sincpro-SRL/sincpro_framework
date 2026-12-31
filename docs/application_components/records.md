# Record operations

Record operations are the reads, edits and imports a screen needs for one entity, written once
by the framework and named by the project. `EntityReads[T]` answers a record, several records, a
select's lookup, a page by criteria, a form preview, the record's history and an export.
`EntityEdits[T]` adds the life of a form: draft, save, discard, delete, archive, restore and
purge. `EntityImports[T]` reads a CSV, JSON or Excel file into the same entity.
`EntityConversation[T]` hangs the record's [conversation](conversations.md) on the same family.

## The problem

A billing back office has forty entities: customers, products, price lists, tax codes, invoices.
Each needs the same screen operations: open one record, list a page, look a record up in a
select by what the user typed, edit it in a form, delete it or move it to a trash, and load
hundreds of rows from the spreadsheet the customer sent.

Written by hand, that is two hundred handlers that almost agree. One list forgets the tenant
filter on its read-by-id. One form overwrites a change another user saved a minute earlier
because it never checked the version. One import issues a query per row to resolve the price
list each row names, and a 20,000-row file takes an hour.

The opposite mistake is just as costly. A generic "save these fields" endpoint lets a client set
`status = "posted"` on an invoice and bypass the rule that a posted invoice needs an open
accounting period. Metadata tells an editor which fields an invoice exposes; it cannot tell
billing whether the invoice may be posted.

## The engineering concept

The reads are the [Repository](https://martinfowler.com/eaaCatalog/repository.html) pattern
(Fowler, Evans) combined with a [Query Object](https://martinfowler.com/eaaCatalog/queryObject.html):
the caller describes what it wants as a `Criteria`, and the repository answers it within the
caller's access. The edits follow [Optimistic Offline Lock](https://martinfowler.com/eaaCatalog/optimisticOfflineLock.html):
a write names the version it read and loses when the record moved. The boundary between a
generic edit and a business transition is Greg Young's
[task-based UI](https://cqrs.wordpress.com/documents/task-based-ui/): a shape is edited
generically, an intent ("post the invoice") is a command of its own.

## How the industry solves it

| Approach | How it works | Trade-off |
|---|---|---|
| Django REST Framework `ModelViewSet` | One class generates list, retrieve, create, update and delete for a model and serializer | Fast to build. Concurrency checks, drafts, soft delete and imports are each added by hand. |
| Spring Data REST | Exposes repositories as hypermedia resources automatically | Zero code per entity. The generated surface is the repository's, not the operations the project chose to publish. |
| Odoo ORM and web client | `search_read`, `read`, `write`, `unlink`; `active` field for archiving; onchange for form previews; import wizard | A complete record life. The write is field-level, so business transitions rely on overrides of `write` and constraints. |
| Hand-written use cases per entity | One Feature per operation | Full control. Duplicated rules drift apart across entities. |

## How Sincpro does it, and why

**Typed DTOs the project names, one Feature per entity.** The project subclasses the framework's
DTO bases with its entity and its response (`class QueryGetCustomer(Get[Customer,
ResponseCustomer])`) and registers them on one Feature. Nothing is generated behind the project's
back: the DTOs are ordinary use cases that every interceptor, permission, contract and test
names, and the project publishes only the ones it registered.

**The entity says how it is read.** `DEFAULT_GET_ID` (a natural key such as `code`),
`DEFAULT_READING` (what one record brings), `DEFAULT_ORDER`, `DEFAULT_DISPLAY` and
`DEFAULT_LITERAL_SEARCH` live on the entity, so every read and every wire answers it the same
way. The caller's `criteria` replaces each part it names and adds its filter to the read's own.

**Every read stays within the caller's reach.** Reads go through the repository, so tenant
filters and [record rules](../core/persistence/access.md) apply to a page, a count and a read by
key alike. A record outside the caller's reach is `AggregateNotFound`, never a permission error
that confirms it exists.

**An edit is a form's life, not a field setter.** `Edit` saves the caller's
[draft](drafts.md) in the context store, stores the record, or discards the draft, with the
`EditAction` it carries. A draft computes the record inside `read_only()`, so a domain method that
writes is refused while the user is still typing. Two tabs that edit the same draft meet as
`DraftConflict`; a save over a record that moved meets `StaleAggregate`. The values pass through
the entity's own computations and checks on save.

**A form works on the record whole.** A list a form sends is every line there is: one left out
of it is taken out, as the relation's `orphans=` says. What nobody read is never told — the field
is absent, not empty — and never taken out. The record of another aggregate is changed by the key
that names it, `customer_id` on an order or `product_id` on a line; what is computed, judged and
shown after that is of the record the key names now, read once for every line of the form.

**Transitions stay explicit.** A command of the project edits the same way by overriding
`change(record, dto)` with the domain's methods, and an intent such as posting an invoice is its
own Feature that checks the invariant. Record operations cover the edits their policies cover;
nothing else.

**A trash, not a hard delete, when the entity says so.** An `ArchivableMixin` entity is archived
out of every list and still found by its key; `Restore` brings it back; `Purge`, run by the
project's cron, deletes what stayed archived long enough. `Delete`, `Archive`, `Restore` and
`Purge` answer a dry run that says what would happen.

**Imports resolve keys in bulk.** An import reads the file a batch at a time inside one unit of
work, resolves every key with one search per entity and kind of key per batch, saves each record
as a save does, and refuses the whole file, naming each cell, unless `skip_invalid=True`. A record
several modules extend is one for every file that names it: the file of a module
[adds to what the core imported](../core/persistence/extensions.md#a-file-of-a-module-adds-to-what-the-core-imported).

## The flow of an edit

```mermaid
sequenceDiagram
    participant Form
    participant Edits as EntityEdits
    participant Drafts as Context store (drafts)
    participant Repo as Repository
    Form->>Edits: Edit(values, version=0)
    Edits->>Repo: read the stored record within reach
    Edits->>Drafts: save draft v1 (computed in read_only)
    Edits-->>Form: record, states, warnings, draft v1
    Form->>Edits: Edit(values, version=v1)
    Edits->>Drafts: save draft v2, or DraftConflict
    Form->>Edits: Edit(action=SAVE, version=v2)
    Edits->>Repo: record moved past origin? StaleAggregate
    Edits->>Repo: change(record), checks, save
    Edits->>Drafts: discard the draft
    Edits-->>Form: record as stored, no draft
```

## Executable example

The example runs on `MemoryRepository`, which answers criteria, versions and archiving the way
the SQL adapter does, and keeps drafts in `InMemoryContexts`.

### The entity, its DTOs and its Features

```python
from dataclasses import dataclass

from sincpro_framework import BoundedContext
from sincpro_framework.context import DraftConflict
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    AggregateNotFound,
    ArchivableMixin,
    Archive,
    Archived,
    Criteria,
    Delete,
    Edit,
    EditAction,
    Entity,
    EntityEdits,
    EntityImports,
    Get,
    Import,
    ImportFormat,
    ResponseEdit,
    ResponseImport,
    ResponsePaginatedQuery,
    ResponseRecord,
    Restore,
    Search,
    StaleAggregate,
)


@dataclass
class Customer(ArchivableMixin, Entity):
    code: str = ""
    name: str = ""
    credit_limit: int = 0

    @classmethod
    def DEFAULT_GET_ID(cls) -> str:
        return "code"


sales = BoundedContext("sales", log_after_execution=False)
sales.store_context_in(InMemoryContexts())                  # where drafts are kept
repository = MemoryRepository()
sales.add_dependency("repository", repository)


class ResponseCustomer(ResponseRecord):
    customer: Customer


class ResponseCustomers(ResponsePaginatedQuery):
    customers: list[Customer]


class ResponseEditCustomer(ResponseEdit):
    customer: Customer


class QueryGetCustomer(Get[Customer, ResponseCustomer]):
    pass


class QueryCustomers(Search[Customer, ResponseCustomers]):
    pass


class CommandEditCustomer(Edit[Customer, ResponseEditCustomer]):
    pass


class CommandArchiveCustomer(Archive[Customer]):
    pass


class CommandRestoreCustomer(Restore[Customer]):
    pass


class CommandDeleteCustomer(Delete[Customer]):
    pass


class CommandImportCustomers(Import[Customer, ResponseImport]):
    pass


@sales.feature(
    [
        QueryGetCustomer,
        QueryCustomers,
        CommandEditCustomer,
        CommandArchiveCustomer,
        CommandRestoreCustomer,
        CommandDeleteCustomer,
    ]
)
class CustomerForms(EntityEdits[Customer]):
    pass


@sales.feature(CommandImportCustomers)
class CustomerImports(EntityImports[Customer]):
    pass
```

### A form: draft, conflict, save

```python
ANA = {"user_id": "ana"}

with sales.context(ANA):
    first = sales(CommandEditCustomer(id="C-1", values={"code": "C-1", "name": "Acme"}))
    assert first.draft is not None and list(repository.fetch_all(Customer)) == []
    second = sales(
        CommandEditCustomer(
            id="C-1", values={"code": "C-1", "name": "Acme SRL"}, version=first.draft.version
        )
    )
    try:
        sales(CommandEditCustomer(id="C-1", values={"name": "Old tab"}, version=first.draft.version))
        raise AssertionError("a second tab on an old draft version loses")
    except DraftConflict:
        pass
    saved = sales(
        CommandEditCustomer(id="C-1", version=second.draft.version, action=EditAction.SAVE)
    )
    assert saved.draft is None and saved.customer.version == 1
    assert sales(QueryGetCustomer(id="C-1")).customer.name == "Acme SRL"      # by its natural key
```

### A form with lines, and a key that names another record

An order owns its lines. The product of a line is another aggregate: the line names it by its key,
and the amount is computed over the product that key names, though the form never sent its price.

```python
from dataclasses import field

from sqlalchemy import Column, ForeignKey, Integer, Text
from sqlalchemy.orm import registry

from sincpro_framework.data_layer.orm import (
    Database,
    Orphans,
    Repository,
    TableRelation,
    map_aggregates,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.ddd import (
    PreviewEntity,
    ResponsePreviewEntity,
    Specification,
    compute,
)


@dataclass
class Product(Entity):
    name: str = ""
    price: int = 0


@dataclass
class OrderLine(Entity):
    order_id: str | None = None
    product_id: str | None = None
    product: Product | None = None
    quantity: int = 1
    amount: int = 0

    @compute(lambda line: line.amount, depends=lambda line: [line.product, line.quantity])
    def amount_of(self) -> int:
        return self.quantity * self.product.price if self.product else 0


@dataclass
class Order(Entity):
    note: str = ""
    lines: list[OrderLine] = field(default_factory=list)
    total: int = 0

    @compute(lambda order: order.total, depends=lambda order: order.lines)
    def total_of(self) -> int:
        return sum(line.amount for line in self.lines)

    @classmethod
    def DEFAULT_READING(cls) -> Specification:
        return Specification.model_validate({"note": {}, "total": {}, "lines": {}})


tables = registry()
map_aggregates(
    tables,
    {
        Product: entity_table(
            "product", tables.metadata, Column("name", Text), Column("price", Integer)
        ),
        Order: entity_table(
            "customer_order", tables.metadata, Column("note", Text), Column("total", Integer)
        ),
        OrderLine: entity_table(
            "order_line",
            tables.metadata,
            Column("order_id", Text, ForeignKey("customer_order.id")),
            Column("product_id", Text, ForeignKey("product.id")),
            Column("quantity", Integer),
            Column("amount", Integer),
        ),
    },
    relations={
        Order: {
            "lines": TableRelation.foreign_key(OrderLine, "order_id", orphans=Orphans.DELETE)
        }
    },
)
database = Database("sqlite://")
tables.metadata.create_all(database.engine)
store = Repository(database)
store.save([Product(id="desk", name="Desk", price=100), Product(id="chair", price=40)])


class ResponseEditOrder(ResponseEdit):
    order: Order


class QueryPreviewOrder(PreviewEntity[Order, ResponsePreviewEntity]):
    pass


class CommandEditOrder(Edit[Order, ResponseEditOrder]):
    pass


orders = BoundedContext("orders", log_after_execution=False)
orders.add_dependency("repository", store)
orders.store_context_in(InMemoryContexts())


@orders.feature([QueryPreviewOrder, CommandEditOrder])
class OrderForms(EntityEdits[Order]):
    pass


with orders.context(ANA):
    typed = [{"id": "l1", "product_id": "desk", "quantity": 2}, {"id": "l2", "product_id": "chair"}]
    orders(CommandEditOrder(id="o1", values={"lines": typed}, action=EditAction.SAVE))

    # the second line picks the desk too: nothing is stored, and its amount is the desk's
    typed[1]["product_id"] = "desk"
    preview = orders(QueryPreviewOrder(id="o1", values={"lines": typed}, changed=["lines"]))
    assert [line["amount"] for line in preview.values["lines"]] == [200, 100]
    assert preview.values["total"] == 300

    # the list sent is every line there is: the first one is taken out
    saved = orders(
        CommandEditOrder(
            id="o1", values={"lines": typed[1:]}, changed=["lines"], action=EditAction.SAVE
        )
    )
    assert ([line.id for line in saved.order.lines], saved.order.total) == (["l2"], 100)
```

### Version checks, the trash and deletion

```python
with sales.context(ANA):
    sales(
        CommandEditCustomer(
            id="C-1", values={"credit_limit": 5000}, origin_version=1, action=EditAction.SAVE
        )
    )
    try:
        sales(
            CommandEditCustomer(
                id="C-1", values={"credit_limit": 0}, origin_version=1, action=EditAction.SAVE
            )
        )
        raise AssertionError("a save over a record that moved loses")
    except StaleAggregate:
        pass

    sales(CommandArchiveCustomer(id="C-1"))
    assert sales(QueryCustomers()).customers == []                            # out of every list
    trash = sales(QueryCustomers(criteria=Criteria(archived=Archived.ONLY))).customers
    assert [one.code for one in trash] == ["C-1"]
    sales(CommandRestoreCustomer(id="C-1"))

    would = sales(CommandDeleteCustomer(id="C-1", dry_run=True))
    assert would.data["display"] == "Acme SRL"                                # nothing deleted
    sales(CommandDeleteCustomer(id="C-1"))
    try:
        sales(QueryGetCustomer(id="C-1"))
        raise AssertionError("a deleted record is not found")
    except AggregateNotFound:
        pass
```

### An import, run twice

The file names each customer by its natural key, so the second run finds both and changes
nothing.

```python
sheet = b"code,name,credit_limit\nC-2,Beta,500\nC-3,Gamma,0\n"
with sales.context(ANA):
    loaded = sales(CommandImportCustomers(content=sheet, format=ImportFormat.CSV))
    again = sales(CommandImportCustomers(content=sheet, format=ImportFormat.CSV))
    assert (loaded.created, again.created, again.unchanged) == (2, 0, 2)
    assert [one.code for one in sales(QueryCustomers()).customers] == ["C-3", "C-2"]
```

## Reference

### Reads: `EntityReads[T]`

| DTO base | Answers | Route under `@rest.resource("/customers")` |
|---|---|---|
| `Get[T, R]` | One record by `DEFAULT_GET_ID`; `draft=True` answers the caller's draft | `GET /customers/{id}` |
| `GetMany[T, R]` | The records of `ids`, in that order; absent ones in `missing` | `GET /customers/many` |
| `LiteralSearch[T, R]` | The short page a select shows for `text` | `GET /customers/lookup` |
| `Search[T, R]` | A page by `criteria`, grouped when the criteria groups; `drafts=True` the caller's drafts; `format` JSON or Parquet | `GET /customers` |
| `DomainEvents[T, R]` | The record's events, oldest first, whichever class it was [read as](../core/persistence/extensions.md); `names` narrows by wire name | `GET /customers/{id}/events` |
| `PreviewEntity[T, R]` | What the record becomes with a form's values, computed, nothing stored | `POST /customers/preview` |
| `Export[T, R]` | Every record the criteria matches, streamed as Parquet, Arrow, JSON Lines, CSV or Excel | `GET /customers/export` |

A key its field cannot hold — `"seventeen"` for a number — names no record: `AggregateNotFound`,
or one more of `missing`. So does a word of a `LiteralSearch`: it is looked up in the fields of
the template that could hold it and the caller may read, its related records included
(`Through("customer", …)`), and one no field could hold finds an empty page.

`reads_from()` is the dependency named `repository` unless overridden. Each read is a method
(`get`, `get_many`, `literal_search`, `search`, `domain_events`, `preview`, `export`) that a
subclass overrides and completes with `super()`. `drafts_by` says whose drafts a form reads:
`Owner.BY_TENANT_AND_USER` by default.

### Edits: `EntityEdits[T]`

| DTO base | Does | Route |
|---|---|---|
| `Edit[T, R]` | `action` is an `EditAction`: `SAVE_DRAFT` (default), `SAVE`, `DISCARD`; `version` is the draft version read; `origin_version` the stored version read for a save without a draft; `changed` limits the recomputation | `PATCH /customers/{id}` |
| `Delete[T]` | Removes the record and the caller's draft; `origin_version` guards it | `DELETE /customers/{id}` |
| `Archive[T]`, `Restore[T]` | Out of every list and back, for an `ArchivableMixin` entity | `POST /customers/{id}/archive`, `POST /customers/{id}/restore` |
| `Purge[T]` | Deletes what stayed archived longer than `older_than`, `batch_size` at a time | `POST /customers/purge` |

`Delete`, `Archive`, `Restore` and `Purge` are `DryRunnable`: `dry_run=True` answers a `Preview`
of what would happen. `ResponseEdit` carries the record, `states` (each field's read-only,
required and visible state), `warnings` and `draft`; a relation nobody read is left out of it.

What a value of `values` means, in an `Edit` as in a `PreviewEntity`:

| Sent | Means |
|---|---|
| a field | The value typed. A field left out stays as it is |
| a list of the records it owns (`lines`) | Every one of them, however many: an `id` it holds is edited in place, any other is a new one under that `id`, one left out is taken out as `orphans=` says |
| a page a read cut: a `cursor` beside the records, or a `count` that is not exact | Refused, pointing at the field (`InvalidValue`): the form never saw the rest, and saving it would take them out |
| an empty list | Every record out, when `changed` names the list or the form's reading brings it. Otherwise nothing: a client whose class starts each list empty sends back one it never read |
| a key (`customer_id`, `product_id` of a line) | The record it names: read again before anything is computed, judged or shown |
| the record of another aggregate (`customer`) | Nothing: it is shown beside its key, and edited in its own form |
| a many-to-many (`labels`) | The records named by their ids, as ids or as the page a read answered |

| Override | Default |
|---|---|
| `change(record, dto)` | Puts the form's values on the record, each read as its field's type |
| `deleting(record, dto)` | Nothing; refuse, record a fact, or wait for the commit for external cleanup |
| `archiving(record, dto)`, `restoring(record, dto)` | Nothing; refuse when the domain says so |
| `purgeable(entity, dto)` | The records archived before `older_than` ago, oldest identity first |

### Imports: `EntityImports[T]`

| Item | Meaning |
|---|---|
| `Import[T, R]` | The file in `content` (bytes); for the bus, a console or a loader |
| `ImportUpload[T, R]` | The file named by an upload id, as REST and MCP publish it |
| `ImportFormat` | `CSV`, `JSON`, `JSON_LINES`, `EXCEL` |
| `ImportMode` | `CREATE_OR_UPDATE` (default), `CREATE`, `UPDATE` |
| `ResponseImport` | `created`, `updated`, `unchanged`, `skipped` (with `skip_invalid=True`), `ignored` columns |
| Options | `columns` renames or drops headers, `decimal`, `date_format`, `booleans`, `encoding`, `batch_size` (500), `origin` for external keys, `dry_run` |

A record is found by its external key, its identity or its natural key (`DEFAULT_GET_ID`). The
steps `rows`, `records`, `resolve`, `build` and `write` are methods to override. An import is a
command of the resource, served as `POST /customers/<name>`.

### Errors

| Error | HTTP | When |
|---|---|---|
| `AggregateNotFound` | 404 | No record within the caller's reach has that key |
| `DraftConflict` | 409 | Another tab saved, stored or discarded the draft since the version this edit names |
| `StaleAggregate` | 409 | The stored record moved past the version the edit or deletion started from |
| `ImportRefused` | 422 | Every record the file could not import, each pointing at its cell |

## What it does not do

- It generates no business transitions. Posting an invoice, shipping an order or closing a
  period is a command of the bounded context with its own Feature.
- It registers no DTO by itself: an operation exists only when the project subclasses its base
  and registers it.
- It schedules no purge. A cron of the project sends `Purge`.
- A deletion records no event by itself; `deleting` records the fact the project wants kept.
- Drafts are per user within a tenant unless `drafts_by` says otherwise; they live in the context
  store and expire with it.
- Reads across several entities, reports and dashboards are queries of the bounded context's
  own, or [analytics](analytics.md).

[Read implementation](../../sincpro_framework/ddd/reads/) ·
[Edit implementation](../../sincpro_framework/ddd/editing/edits.py) ·
[Import implementation](../../sincpro_framework/ddd/importing/) ·
[Resource routes](../../sincpro_framework/entrypoints/domain/resources.py) ·
[Framework read tests](../../tests/entrypoints/test_framework_reads.py) ·
[Drafts](drafts.md) ·
[Resources](../entrypoints/resources.md) ·
[Operation contracts](../entrypoints/contracts.md)
