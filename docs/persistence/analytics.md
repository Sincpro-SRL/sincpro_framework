# Analytics from the model: computed fields, dates on the caller's clock, fields of another record

Define the entity and its table, and group, filter, order and total by things that are **not
columns** — a balance, a status, the month of the year — without writing the SQL of a query.
The same criteria answers the same numbers in a memory store (what a project tests against) and
in SQL (what it runs on); `tests/data_layer/orm/test_model_driven_analytics.py` holds both to
one set of rows.

## A computed field

```python
from dataclasses import dataclass
from decimal import Decimal

from sincpro_framework.ddd import Entity, computed


@dataclass
class Invoice(Entity):
    total: Decimal = Decimal("0")
    paid: Decimal = Decimal("0")
    balance: Decimal = computed(
        sql=lambda t: t.total - t.paid,
        python=lambda self: self.total - self.paid,
        default=Decimal("0"),
    )
```

`balance` is not a column and is never written. `sql` is an expression over the table's columns
(`t.total`) that SQLAlchemy runs; `python` is the same value over a record, which is what a
memory store answers. `map_aggregates` maps the `sql` as a `column_property`, so the field is read
with the row and is filtered, ordered and grouped like a column:

```python
from sincpro_framework.ddd import Condition, Criteria, Operator
from sincpro_framework.ddd.criteria import Grouping, GroupingLevel, Measure

owing = Criteria(selection=Condition(field="balance", operator=Operator.GT, value=0))

by_owner = Criteria(
    grouping=Grouping(
        group_by=(GroupingLevel(field="owner"),),
        measures={"owing": Measure(function="sum", field="balance")},
    )
)
```

What it is, exactly:

| | |
|---|---|
| Declared | `computed(sql=…, python=…, default=…)` on the dataclass field; at least one of `sql` and `python` |
| Not an `__init__` argument | and a store ignores a value written to it |
| Published | `Meta.fields["balance"]` with `computed=True`, `readonly=True`, `groupable=True` and the `aggregates` its type takes |
| `sql` | receives the table's columns; a column the table lacks is refused when `map_aggregates` runs, naming the field |
| `python` | optional. Without it a memory store **refuses** to filter, order or group by the field, instead of guessing a value that quietly differs from SQL |
| A record not yet read from a store | holds the `default` (and `None` once the class is mapped): the value exists after a read |
| A record saved | answers the value `sql` computes over the row it wrote, after its unit of work closed too: the session reads it back before the commit, one `SELECT` per thousand records saved |
| Cost | the expression is part of every `SELECT` of the entity. A subquery over another table is allowed and costs what it costs |

**The two implementations have to agree.** `ComputedFieldsContract`, in
`sincpro_framework.runtime.testing.contracts.computed_fields`, puts both in front of the same rows:

```python
from sincpro_framework.runtime.testing.contracts.computed_fields import ComputedFieldsContract


class TestInvoiceBalance(ComputedFieldsContract):
    entity = Invoice

    def make_store(self):
        ...  # a store holding some invoices
```

## The part of a date

A **grain** cuts a date into ranges (`2026-03`); a **part** extracts the number (`3`), so every
March groups together whatever the year:

```python
from sincpro_framework.ddd.criteria import GroupingLevel, Part

GroupingLevel(field="posted_at", part=Part.MONTH)         # 1 … 12
GroupingLevel(field="posted_at", part=Part.DAY_OF_WEEK)   # 1 (Monday) … 7
```

`Part` is `YEAR`, `QUARTER`, `MONTH`, `ISO_WEEK`, `DAY_OF_WEEK`, `DAY_OF_MONTH`, `HOUR`. One level
takes a grain or a part, not both. A group of a part has **no filter that opens it** («every
March» is not a condition on the date): `Bucket.openable` is `False`, its `criteria` is its
parent's, and asking for a page of ids per group over a part is refused. Another engine is taught
its words with `register_part_translator(dialect, translator)`, as `register_grain_translator`
does for grains. The quarter is also a grain (`2026-Q3`).

## Groups with no rows

A group that happens to be empty is silently absent from a grouping, and a chart with a hole in its
axis lies. `GroupingLevel(fill=True)` lists every value the level can take, with a count of 0:

```python
GroupingLevel(field="state", fill=True)                      # every choice of the enum
GroupingLevel(field="settled", fill=True)                    # False and True
GroupingLevel(field="posted_at", part=Part.MONTH, fill=True) # 1 … 12
GroupingLevel(field="posted_at", grain=Grain.MONTH, fill=True)  # every month the filter spans
```

An empty group's count is 0, its `count` and `count_distinct` folds are 0 and every other fold is
`None`. A date **grain** needs the filter to bound the field at both ends (`>=`/`<`, or
`between`): an axis with no ends has no «every», and it is refused saying so. A level with no
choices to list cannot be filled. A filled level is completed under every parent it has, and
cannot be combined with `where_measures` or a page of groups, which decide over groups the rows
made. Under a chosen `order` the empty groups follow the others.

## A date on the caller's clock

A row stores an instant; a person reads a date. An order placed at 02:00 UTC on 1 December was
placed on 30 November in La Paz, so «sales by month» seen from La Paz counts it in November.
A grain or a part over a date-time is cut on the time zone of the call — the context's
`timezone`, an IANA name (`America/La_Paz`), the same one `today` is read on — and on UTC
without one; never on the database server's zone.

```python
with bus.context({ContextKey.TIMEZONE: "America/La_Paz"}):
    bus(MonthlySales(...))   # GroupingLevel(field="placed_at", grain=Grain.MONTH)
```

| | |
|---|---|
| A stored date-time | is an instant: one with no zone is UTC, as every write of the framework stores it |
| PostgreSQL, DuckDB | `timezone(zone, timezone('UTC', column))` — the engine's own IANA database; a `timestamptz` column is converted once |
| SQLite | a function every connection is given (`sincpro_local_time`), the same Python `zoneinfo` conversion |
| Memory store | the same conversion, on the part of a date it takes |
| A group's criteria | the caller's month back as instants: `>= 2026-11-01T04:00Z` and `< 2026-12-01T04:00Z` — a half-open range, so a clock change inside it moves nothing |
| A `date` field | is the same day everywhere: never moved, and its group opens by days |
| A date-time with no value | is the empty group, and its criteria selects exactly those rows |

Another engine is taught the conversion with `register_local_time_translator(dialect,
translator)`. This is the practice of the frameworks that do it: store UTC, convert at the edge
with the IANA database — `AT TIME ZONE` / `timezone()` in PostgreSQL, a function registered per
connection where the engine has no zones (Django's `TruncMonth` with `USE_TZ` does both, Odoo's
`read_group` reads `date_trunc` over `timezone(tz, timezone('UTC', column))`).

## A field of another record

A level names a path, as a filter does: `customer.country` groups orders by the country of their
customer.

```python
by_country = Criteria(
    grouping=Grouping(
        group_by=(GroupingLevel(field="customer.country"), GroupingLevel(field="state")),
        measures={"total": Measure(function=MeasureFunction.SUM, field="total")},
    )
)
```

| | |
|---|---|
| The steps | every name but the last is a to-one relation the database keeps (a foreign key); the last is a field of the record reached, or a to-one relation of it |
| A group of a relation | its `value` is the key the row holds; `Bucket.display` names the record (`Meta.display`, in the call's language); its order by its own value places by the display when it can be ordered, then the key |
| The SQL | one `LEFT JOIN` per crossing, shared by levels that start the same way, in the same statement as the level |
| No record reached | an order with no customer, or a customer with no country, is in the empty group (`value` `None`) — last ascending, first descending, on every engine |
| Opening a group | its criteria crosses with `through`, reading the relation as the join reads it: what a group counts is what its criteria selects, the empty group too |
| What the caller may not read | the joined record is read within the execution's data filters: one it may not read names no group (its `display` is `None`) and its key stays the key the row holds. A display field it may not read is withheld the same way; a step through a field it may not read is refused |

Refused by name, before a statement exists:

- **A to-many relation** (`lines.product`): an order would be in as many groups as it has lines,
  and every measure folded once per line — an answer that looks right and is not. Group the
  lines instead.
- **A relation a resolver or another bounded context answers**: there is no table to join.
- **A step that is no relation, or a field the record reached does not have.**
- **A path in a memory store**: it has no relations to cross, and it does not guess.

## A fold the type takes

A measure is checked against what its field's type folds (`FieldMeta.aggregates`), the same list
a client is given: `sum` over a text, or `bool_and` over a number, is refused naming the field and
what its type folds. A `Money` folds nothing: it holds its currency with its amount, and a sum
would add bolivianos to dollars. Fold the amount of one currency, grouping by the currency.

`avg` is the average of the values present, as SQL computes it: a row with no value is not a 0.

## More folds

`median` (the 0.5 percentile, no argument), `bool_and` and `bool_or` (booleans only). `Meta`
publishes which functions each field takes (`FieldMeta.aggregates`), so a client offers exactly
those. SQLite has no percentile, so `median` is refused there, by name; a memory store answers it.

## Not here, on purpose

Computed over a **relation** (a count or sum of children), grouping across a **to-many**
relation, named measures and dimensions on the entity, totals in one statement (`GROUPING SETS`)
and window measures (running total, rank) are not built: see
[the specification](../spec/persistence.md) for where each stands.
