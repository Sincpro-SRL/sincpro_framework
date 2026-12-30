# Criteria and query semantics

`Criteria` is the one object a caller sends to ask a repository for records: which ones
(`selection`), in what order (`order`), how many and from where (`pagination`), what to bring of
each (`specification`), how to split them (`grouping`), how hard to count (`count`) and whether
archived rows count (`archived`). It is data, not code: the same JSON comes from a Python script,
a Feature, a generated TypeScript client or an AI tool call, and every repository reads it.

## The problem: a list screen, four clients, one query language

Billing has an "open invoices due this month" list. The web app wants it sorted by due date, 80
per page. The mobile app wants the next page while scrolling. An assistant connected over MCP
wants "open invoices over 500". A finance export wants every row.

Without a shared query language each client gets its own endpoint (`/invoices/open`,
`/invoices/open-over`, …), or the service accepts raw SQL fragments and every client becomes
responsible for not leaking another tenant's rows. Paging by `OFFSET` also breaks under writes:
a row inserted while the user scrolls shifts every later page and one invoice appears twice.

## The engineering concept

- **Query Object** ([Fowler, PoEAA](https://martinfowler.com/eaaCatalog/queryObject.html)): a query
  represented as an object a mapper translates to SQL, so callers never write SQL.
- **Specification** (Evans and Fowler, [Specifications](https://martinfowler.com/apsupp/spec.pdf)):
  a boolean predicate over domain objects, composed with and/or/not, that can be evaluated in
  memory or translated for a store.
- **Keyset pagination** (the "seek method", [Use The Index, Luke](https://use-the-index-luke.com/no-offset)):
  continue after the last row's sort key instead of skipping N rows, so a page costs the same at
  row 10 or row 10 million and concurrent inserts never duplicate a row.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| Django `QuerySet`, SQLAlchemy `select()` | A query builder in the server's language | Powerful, but not data: a client cannot send one |
| Odoo domains (`[("state", "=", "open")]`) | A list-of-triples filter sent over RPC | Data, compact; paging by offset, grouping by a separate call |
| OData `$filter`, GraphQL arguments | A query language in the URL or schema | Standardized, but a large surface to implement and secure |
| Endpoint per screen | One handler per list | Simple to start; the number of endpoints grows with every screen |

## How Sincpro does it, and why

- **One object for every read.** `Criteria` is a pydantic model with a published JSON Schema, so
  every gateway validates it and the TypeScript client builds it with types.
- **A deliberately small filter language.** Conditions over the aggregate's own fields combined
  with `all` / `any` / `negate`, plus `through` to ask about related records. No joins, subqueries
  or computed SQL: what it cannot say is a repository method of its own. The small language is
  what makes every repository (SQL and in-memory) answer it the same way.
- **The operator is the symbol** (`">="`, `"like"`, `"is null"`), and the metamodel publishes
  which operators each field accepts, so a client builds its filter form from the schema.
- **Keyset paging by default.** A page answers an opaque cursor; the next page sends it back. The
  order always ends with the identity as a tie-breaker, so the sequence is total and stable.
  `Offset` exists for "go to page 7"; it is a different strategy, not a different object.
- **Counting has a price, so the caller chooses it.** `CountMode.CAPPED` (default) counts up to a
  ceiling and answers `Count(exact=False)` past it (a client shows `10000+`); `EXACT` counts to the
  end; `NONE` skips it. When nothing follows the page read — the first page, or one by `Offset` —
  its rows say the total: it is exact in every mode but `NONE`, with no second query.
- **The caller's selection is never the security boundary.** Tenant filters and record rules are
  added by the repository on every read ([access](access.md)); a client cannot remove them by
  sending a different `Criteria`.
- **Archived rows are a default, not an absence.** A search excludes them unless
  `archived=Archived.INCLUDED` or `ONLY`; a lookup by id never skips them.

<a id="selection"></a>

## The shape on the wire

```json
{
  "selection": {"all": [
    {"field": "state", "operator": "=", "value": "open"},
    {"field": "total", "operator": ">=", "value": 500}
  ]},
  "order": [{"field": "due"}],
  "pagination": {"limit": 5},
  "count": "exact"
}
```

```mermaid
sequenceDiagram
    participant C as Client
    participant G as Gateway
    participant R as Repository
    C->>G: Criteria (JSON)
    G->>R: search(Invoice, criteria)
    R->>R: add tenant and record-rule filters
    R->>R: order + id tie-breaker, limit + 1
    R-->>C: page, count, cursor
    C->>G: same Criteria + cursor
    G->>R: rows after the cursor's sort key
```

## Executable example

Twenty invoices; ask for the open ones of 500 or more, five at a time, ordered by due date.

```python
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Criteria, Entity
from sincpro_framework.ddd.criteria import Cursor, Pagination


@dataclass
class Invoice(Entity):
    customer: str = ""
    state: str = "open"
    due: date = date(2026, 1, 1)
    total: Decimal = Decimal("0")


invoices = MemoryRepository()
with invoices.context():
    invoices.save(
        [
            Invoice(
                customer=f"C{n:02}",
                state="open" if n % 3 else "paid",
                due=date(2026, 1, 1 + n),
                total=Decimal(100 * n),
            )
            for n in range(1, 21)
        ]
    )

criteria = Criteria.model_validate(
    {
        "selection": {
            "all": [
                {"field": "state", "operator": "=", "value": "open"},
                {"field": "total", "operator": ">=", "value": 500},
            ]
        },
        "order": [{"field": "due"}],
        "pagination": {"limit": 5},
        "count": "exact",
    }
)
first = invoices.search(Invoice, criteria)
assert [one.customer for one in first] == ["C05", "C07", "C08", "C10", "C11"]
assert first.count is not None and first.count.value == 11 and first.count.exact
assert first.cursor
```

The next page sends the same criteria with the cursor. It continues after the last row's sort key:

```python
following = invoices.search(
    Invoice,
    criteria.model_copy(
        update={"pagination": Pagination(limit=5, strategy=Cursor(token=first.cursor))}
    ),
)
assert [one.customer for one in following] == ["C13", "C14", "C16", "C17", "C19"]
```

## Reference

| Part | Type | Default | Meaning |
|---|---|---|---|
| `selection` | `Condition` · `All` · `Any` · `Not` · `Through` | everything | `{"field", "operator", "value"}`; `{"all": [...]}`, `{"any": [...]}`, `{"negate": ...}`, `{"through": "lines", "selection": ...}` |
| `order` | `tuple[Sort, ...]` | the entity's `DEFAULT_ORDER` | `{"field": "due", "descending": false}`; the identity is always appended as tie-breaker |
| `pagination` | `Pagination(limit, strategy)` | `Cursor()` | `strategy`: `Cursor(token=…)` (keyset) or `Offset(rows=…)` |
| `specification` | field → how to bring it | the entity's `DEFAULT_READING` | Which fields and relations each record carries |
| `grouping` | `Grouping(group_by, measures, where_measures, order, pagination)` | none | Levels like `{"field": "due", "grain": "month"}`, measures like `["sum", "total"]`; one statement per level |
| `count` | `CountMode` | `CAPPED` | `NONE`, `CAPPED`, `EXACT` |
| `archived` | `Archived` | `EXCLUDED` | `EXCLUDED`, `ONLY`, `INCLUDED` |

Operators (`Operator`): `=`, `!=`, `in`, `not in`, `like`, `starts with`, `>`, `>=`, `<`, `<=`,
`between`, `is null`, `contains`, `not contains`. Which ones a field accepts depends on its type and
is published per field by the metamodel. Some have a rule of their own, the same in memory and on
every engine:

- `like` and `starts with` ignore case and accents — `impresion` finds `Impresión` — and read `%` and
  `_` as text.
- `contains` asks for one member of a list, as it was written: `"raw"` is not `"Raw"`. On PostgreSQL a
  `jsonb` column, which is what `TypedJson(list[str])` declares, is asked with `@>`, and a GIN index
  serves it: over 200,000 rows, 0.3 ms with one and 15 ms without.
- `in []` is nobody, and `not in []` leaves nobody out, the records with no value neither.

```python
from sqlalchemy import Column, Index, MetaData, Table, Text

from sincpro_framework.data_layer.orm import TypedJson

groups = Table(
    "group",
    MetaData(),
    Column("id", Text, primary_key=True),
    Column("member_ids", TypedJson(list[str]), nullable=False),
    Index("group_member_ids", "member_ids", postgresql_using="gin"),
)
```

**A value is read as what its field holds**, whoever wrote it: a URL sends every value as text, a
form sends an empty box as `null`. Memory and every engine read it alike, before asking:

| Written | Asked |
|---|---|
| `boxes > "7"` | `boxes > 7` |
| `code = 7`, a text field | `code = "7"` |
| `sent_at > "2026-03-07T12:00:00"` | noon in UTC, when no zone is written |
| `sent_at >= "2026-03-07"`, `sent_at >= {"$": "today"}` | since that day started, on the clock of whoever asks |
| `sent_at <= "2026-03-07"`, `sent_at = "2026-03-07"` | until that day is over; any moment of it |
| `sent_at <= "2026-03-07T15:00:00"` | until that moment |
| `due = "2026-03-07T02:00:00Z"`, a date | the day it was then, on the clock of whoever asks |
| `note = null`, `note != null` | the records without a note, the ones with one |
| `floor not in [null, 1]` | the floors that are not 1; `null` is no member of a list |
| `boxes = 59171234567`, larger than the column holds | none — and every one is below it |
| `boxes > "seven"`, `due = [7]` | dropped, `bad_value`: no field of that type could hold it |

A dropped condition is answered without, and the page says so, because a criteria lives in links
that outlive the schema. A filter over the groups (`where_measures`) reads its values as what each
measure answers, and refuses the ones it cannot (`InvalidCriteria`): groups have nowhere to say it.

**A day belongs to a clock.** The clock is the context's `timezone`, UTC without one. Over a date-time a
day is the whole of it on that clock — written (`"2026-03-07"`, a `date`), alone or in a range, or read when
the filter runs (`today`, a named period, the start of one) —: `<=` and `between` count what happened that
night, `=` any moment of it, `>` what came after it. A value that says a time is that moment and no other.
Over a date a moment is the day it is there: the day it writes, when nobody said a clock. A group of a date-time cut to a `grain` (every month
of time) or a `part` (every March, whatever the year) is cut on the same clock. A date names the same day
everywhere: no clock moves it, nor a text that starts with one (`2026-12-01`). A field that holds no date
cannot be cut, and is refused; so is a text, when one of the records asked for holds no date in it.

**The groups of a choice come as its enum declares them** — `open`, `paid`, `cancelled` —, and not by
the letters of what is stored: whoever reads them follows a process, not the alphabet. A stored value
that is no choice any more goes after them and the empty group last. The same holds for `distinct` and
the axes of a `pivot`; `order` still places rows by the stored value.

**A group opens on the records it counts.** Each carries its own `criteria`, the question's narrowed to
its value or its range of time — to the days it is written with, for a text that writes a date: a screen
sends it back as it came to list them. A `part` is the exception — "every March" is no range — and says so
with `openable: false`. A list, a translation or an embedded value is not one value to split by, and is
refused.

A page (`EntityCollection`) carries `count` (`Count(value, exact)`), `cursor` (the token for the
next page, `None` at the end) and `dropped` (parts of the criteria a reader could not apply). Beside
groups, `count` is every record that matches; when the question asks for the first rows of every group
too, it is how many rows were answered.

**The answers are written down.** Two files of questions and answers hold every engine to one contract:
`criteria-parity.json` (which records each filter brings) and `criteria-answers.json` (pages, order,
cursors, dropped parts, clocks, groups and measures, and what is refused, with its words). Memory, SQLite
and PostgreSQL run them here, and `@sincpro/criteria` runs the same two in TypeScript.
`make criteria-contract` writes them again.

## What it does not do

- No joins, subqueries or computed expressions in the filter; write a repository method for them.
- The caller's selection never widens what the service allows; tenant and access filters are
  always added.
- A cursor is opaque and bound to its order; change the order and start from the first page.
- `CAPPED` counts are lower bounds past the ceiling by design; ask `EXACT` when the number matters.
- Presentation state (expanded groups, visible columns) is not part of a `Criteria`.

[Criteria source](../../../sincpro_framework/ddd/criteria/) ·
[Criteria tests](../../../tests/ddd/criteria/) · [Repository examples](guide.md)
