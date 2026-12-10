# Archived records

An archived record is put away, not gone. `ArchivableMixin` gives an entity `archived_at`, the
moment it was put away, and that column is the only fact stored: `record.is_archived` reads it.
Invoices still point at an archived customer, a report still counts last year's archived
products, and an id still finds its record.

So archiving is a **default of a list**, never an absence:

> **A collection brings the live records unless it is asked otherwise. A read by identity
> always finds the record, archived or not. Whatever is asked explicitly wins.**

## What each reading brings

| Reading | Archived records | Why |
|---|---|---|
| `search`, `count`, groups, measures, export, `Search[T]`, `LiteralSearch[T]` | left out by default | a list of records: the default mask applies |
| a write by criteria (`update_all`, `remove_all`) | left out by default | it reaches what a search would select |
| a to-many relation (`Order.lines`), loaded or crossed with `through` | left out by default | a collection, like a search |
| `repository.get`, `browse` | found | asked by its identity |
| `Get[T]`, `GetMany[T]`, a preview, `Edit`, `Delete`, `DomainEvents[T]` | found | asked by its key |
| a to-one relation (`Order.customer`), loaded, crossed with `through` or grouped by | found | the order points at that one record by its identity |

Scope and data filters (a tenant, a record rule) still apply to every reading: what is found by
identity is found **within reach**, never around it.

A to-one makes the difference visible. Grouped by `customer`, the orders of an archived customer
are in that customer's group, not in the empty one; a filter `customer.name = "Bo"` finds the
orders of an archived Bo; an order read with its customer brings that customer.

## Asking for them: `archived`

One option of the criteria says which records of an archivable entity a reading brings:

| `archived` | Brings |
|---|---|
| `excluded` — the default | the live records only |
| `only` | the archived records only — a trash |
| `included` | live and archived together |

```python
from sincpro_framework.ddd import Archived, Criteria

repository.search(Customers, Criteria(archived=Archived.ONLY))        # the trash
QueryListCustomers(criteria=Criteria(archived=Archived.INCLUDED))     # every customer
```

```json
{"archived": "only"}
```

It is the same on every wire and in `criteria.schema.json`, so a screen offers «Active /
Archived / All» by setting one value. An entity that is not `ArchivableMixin` ignores it.

**A filter on `archived_at` decides when `archived` is left unset.** A criteria that names
`archived_at` in its selection — the ones archived this month, say — is read as written, without
the default mask:

| The criteria | Brings |
|---|---|
| `Criteria()` | the live records |
| `Criteria(selection=archived_at >= 2026-12-01)` | the records archived since December |
| `Criteria(archived="only", selection=name = "Bo")` | the archived Bo |
| `Criteria(archived="excluded", selection=archived_at is not null)` | nothing: both apply |

Set explicitly, `archived` is applied besides the selection, as any other part of the criteria.

## Who decides: the levels

From the bottom up, each level can replace the one below it — except a relation's scope, which is
what the relation *is*:

| Level | Where it is written | What it does |
|---|---|---|
| 1. The store | nothing to write | `excluded`: a list brings the live records |
| 2. The entity's default reading | `DEFAULT_READING`, a node per relation | the default of every `Get` / `Search` of the entity; the caller replaces it |
| 3. A relation's scope | `TableRelation.foreign_key(…, scope=Criteria(archived=…))` | fixed: a node cannot widen it |
| 4. The caller | the criteria of the request: `archived`, a node's `archived`, or a filter on `archived_at` | wins over levels 1 and 2 |

**Level 2 — the entity's default.** A node of `DEFAULT_READING` is a criteria, so it carries
`archived` for that relation:

```python
@dataclass
class Order(Entity):
    lines: EntityCollection[Line] = …

    @classmethod
    def DEFAULT_READING(cls) -> Specification:
        return Specification.model_validate({
            "number": {},
            "lines": {"archived": "included"},       # an order shows its archived lines too
        })
```

**Level 4 — the caller.** What the caller names replaces the default part by part
(`Criteria.replaced_by`): its own node for `lines` puts its own `archived` in place of the
entity's; a caller that sends nothing reads the entity's default.

```json
{"specification": {"number": {}, "lines": {"archived": "excluded"}}}
```

**Level 3 — a relation's scope.** A scope declares what the relation reaches; the caller's node is
merged into it (`Criteria.merged_with`) and can only narrow it. A scope that names `archived`
holds it:

```python
"live_lines": TableRelation.foreign_key(
    Line, identified_by="order_id", owned=False, scope=Criteria(archived=Archived.EXCLUDED)
),
```

A node asking `{"archived": "included"}` of `live_lines` still reads the live lines. A scope that
says nothing of `archived` takes the node's.

**Crossing with `through`.** A `through` carries a selection, not a criteria: inside it, a
to-many leaves its archived records out unless the inner selection names `archived_at`; a to-one
reaches its record either way.

```json
{"through": "lines", "selection": {"field": "archived_at", "operator": "is_null", "value": false}}
```

The orders with some archived line.

**Memory holds a record with its relations whole.** `MemoryRepository` answers `archived` for the
records it lists, and leaves a to-many's archived records out of a `through`, the same as SQL. A
node of the specification does not shape the relations it already holds, and a relation's scope
is declared on the table — both are the database's question, as for any specification.

## Extending it

- **A list that always brings both** — a Feature's own rule that the caller cannot change, the
  way a scope holds it: `Criteria(archived=Archived.INCLUDED).merged_with(dto.criteria)`.
- **A list that brings both unless the caller says otherwise** — a default the caller replaces:
  `Criteria(archived=Archived.INCLUDED).replaced_by(dto.criteria)`.
- **A trash screen** — `Search[T]` with `archived=only`; `Restore[T]` and `Purge[T]` act on what it
  lists ([edits](edits.md#a-trash-archive-restore-purge)).
- **One rule for every store** — `archived_mask(entity, criteria)`, beside `ArchivableMixin`, is
  what memory and SQL both add to a list; `archived_too(entity, where)` is what a read by
  identity adds so the mask stays off.

## Why it works this way

- **Archiving is what a business calls deleting, and nothing is lost.** A default that made a
  record disappear from a read by its id would answer «not found» for a record an invoice points
  at.
- **A default narrows a list, never a fact.** The mask is the store's convenience for screens; a
  caller that needs more asks for it in the same criteria it already sends.
- **One categorical option, not a boolean column.** `archived_at` already says whether and since
  when; a second stored flag would one day disagree with it.
- **Explicit beats implicit.** A screen sets `archived` instead of writing conditions on a column,
  and a filter that does name `archived_at` is read exactly as written.
