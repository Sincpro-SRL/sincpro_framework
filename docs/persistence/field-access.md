# Field access — the fields an execution may not read, nor change

A [data filter](data-filters.md) decides which rows an execution reaches; a field access decides
which of their columns: the fields of an aggregate it may not read, and the ones it may not
change. It knows nothing of identities nor of permissions — auth applies one per call from the
`field_rule`s it declares ([auth](../auth/README.md#the-data-a-caller-may-touch-record-rules-and-field-rules)),
and any other code may apply its own.

## What it is

```python
from sincpro_framework.ddd.field_access import FieldAccess


class NoMargins(FieldAccess):
    def unreadable(self, aggregate):
        return frozenset({"margin"}) if aggregate is Invoice else frozenset()

    def unwritable(self, aggregate):                     # optional
        return frozenset({"price"}) if aggregate is Invoice else frozenset()
```

| Member | Meaning |
|---|---|
| `unreadable(aggregate)` | the fields of `aggregate` the execution may not read — none by default |
| `unwritable(aggregate)` | the fields it may not change — none by default; auth answers every unreadable one too |
| `refusal(aggregate, field, writing)` | what reading or changing one raises — `InvalidCriteria` / `InvalidValue` by default; auth answers `PermissionDenied`, naming what the field takes |

## How it is used

```python
with FieldAccess.applied(NoMargins()):        # this block and everything it calls
    bus(QueryGetInvoice(id=...))              # the invoice, no margin
```

The nearest block decides, a nested Feature and a thread handed the context inherit it, and
nothing of it is stored: like a filter applied to an execution, it is a transparent scope of the
process. Code outside any block reads and writes every field. It judges what a caller sends and
what it is answered — never what the code reads, nor what the framework adds to a read (the key
a record is found by, the execution's data filters, the entity's own order): those read every
field.

| Door | A field it may not read | A field it may not change |
|---|---|---|
| an answer — `Get`, `GetMany`, `Search`, `LiteralSearch`, the project's own `ResponseRecord` / `ResponseRecords` / `ResponsePaginatedQuery`, a field mask naming it | left out | — |
| `PreviewEntity`, a new record's defaults, a draft, `Resolve` | left out | — |
| `DomainEvents` — a change-tracking event's `changes`, the record's display | left out | — |
| `Export` — Parquet, Arrow, JSON Lines, the CSV or Excel an import reads | not a column | — |
| a filter the caller sent — the selection, across a relation, in a field mask's nested criteria | dropped and reported in `dropped` (`not_readable`) | — |
| the text of a select (`LiteralSearch`) | never matched against it | — |
| an order, a grouping level or a measure the caller sent | refused | — |
| `apply_values` — `Edit`, `Import`, `PreviewEntity`, a line built new | refused whatever its value | refused when the values change it |

The criteria a built-in read takes passes through `readable_criteria` before a store sees it; a
project's own Query that takes a criteria from its caller does the same:

```python
asked, dropped = readable_criteria(Invoice, dto.criteria)   # sincpro_framework.ddd.reads.readable
```

An answer is written by what was applied when it was built: a wire serializes it after the use
case returned, under no block, and the response remembers the field access it was made under
(`field_access`).

## Extending it

One method per question, each asked with the aggregate's class — an extension of an entity is
asked as itself, so a rule written for the entity holds it through its bases when the policy
says so (auth's does). A policy is asked often — every record of a page —: answer from memory,
or remember the answer for the call, as auth does per aggregate.

## Why the caller's input, and why it drops a filter and refuses an order

The framework's own conditions read every field: a record found by a key the caller may not read
is still the record it names, and a record rule over a hidden field still narrows. Only what the
caller sends could probe a value it may not see, so only that is judged.

A filter on a field nobody may read is dropped as every condition a model cannot use is: the
page is never narrowed by a value its caller may not see, so it tells nothing of it, and the
caller is told what was dropped. An order or a fold cannot be dropped without answering
something else than what was asked: refused. A change is refused, never dropped in silence — a
form that saved and lost a value is worse than one that said why it could not —, and a field the
caller may not read is refused whatever its value: refused only when it differed, the answer
would tell which value is held.

## Edges

What the code assigns to a record is the code's: `apply_values` judges the values a caller sent,
not `invoice.price = …` in a Feature, nor what a computation of the entity writes. What the
code reads is the code's too: a `pluck` or a measure in a Feature answers every field, and a use
case that answers them says so in what it requires. A `text()` statement is not read through
it. An answer of the project's own that is none of the
answer bases — a `DataTransferObject` holding an entity in a field of its own — writes what its
code put in it: the code leaves out what `FieldAccess.current().unreadable(Invoice)` names.
