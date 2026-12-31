# Analyse and export what a query answers

The rows that a query answers are read once and held by column. A narrower filter is answered from them, without
asking the database again, and they are handed to pandas, polars or DuckDB, which do the rest. When what is needed is
everything, it goes out as a file, a page at a time.

## The problem: the report that asked the database for every click

Somebody opens the sales of September, filters by a journal, goes back, filters by another, adds up and sorts. Each
click is a query over two million lines, in the same database where other people are selling.

At the end they want it in a spreadsheet. A program asks for it in pages of 40 during an hour. While it reads, somebody
corrects an entry, so it is in the file twice or it is not there. And the amounts arrive as numbers with a decimal
point that is not exact, because the format has no other.

## The engineering concept

- **By column and with its type.** [Arrow](https://arrow.apache.org/overview/) keeps together the values of a column, in
  memory, and [Parquet](https://parquet.apache.org/docs/overview/) in a file. A program gives them to another
  [without copying or converting](https://arrow.apache.org/docs/format/CDataInterface/PyCapsuleInterface.html).
- **What was read answers a narrower question only if it is whole.** The total of a page is not the total.
- **Beyond a size, the analysis goes elsewhere**: a
  [reporting database](https://martinfowler.com/bliki/ReportingDatabase.html), with its copy of the data.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| A query for each click | The database filters and adds up | Always up to date. It is the one that is selling |
| [`pandas.read_sql`](https://pandas.pydata.org/docs/user_guide/io.html#sql-queries) | A text of SQL, and a frame | Three lines. It goes around the permissions and the company of whoever asks, and an amount becomes an inexact number |
| A reporting database, with a tool such as [Metabase](https://www.metabase.com/docs/latest/) | A copy, made for analysis | The way for years of history. What it says is of last night, and the permissions are written again |
| Pages of JSON | The same service that the screens use | Nothing to build. Slow, with no types, and it changes while it is read |

## How Sincpro does it, and why

- **It asks as any other reading.** The same `Criteria` and the same repository, so the company, the
  [rows and the fields](../core/persistence/access.md) that the caller may see are the ones of always.
- **A page that was read is not read again.** `QueryCache` holds it by what was asked. Asking for more goes on from where
  it was.
- **`narrow` answers from what is held, or says that it cannot.** From a frame that stopped at a page nobody knows which
  rows are missing, so it is refused.
- **The types are the ones of the model.** A decimal is exact, and a day is a day. They come from the entity and not from
  guessing over the first rows.
- **It computes nothing.** Adding up and grouping is what polars and DuckDB do well.
- **A file is one photograph.** Every page of an export is read in the same transaction, so what somebody corrects in the
  middle does not appear.

```mermaid
flowchart LR
    Criteria["Criteria<br/>posted lines"] --> Cache["QueryCache"]
    Cache -->|"only the pages it does not hold"| Repository[("Repository")]
    Cache --> Frame["DataFrame, whole"]
    Frame -->|"narrow, sort, select: no reading"| Frame
    Frame -->|"Arrow, no copy"| Libraries["polars · DuckDB · pandas"]
    Frame --> Client["Parquet, Arrow or JSON, to a client"]
    Repository -->|"a page at a time, one transaction"| File["Parquet · Arrow · JSON lines · CSV · Excel"]
```

## Executable example

### The rows

```python
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Criteria, Entity


@dataclass
class InvoiceLine(Entity):
    journal: str = ""
    state: str = ""
    posted_at: date = date(2026, 1, 1)
    amount: Decimal = Decimal("0")


class CountedLines(MemoryRepository):
    def __init__(self) -> None:
        super().__init__()
        self.reads = 0

    def search(self, target, criteria=None, for_update=False, skip_locked=False):
        self.reads += 1
        return super().search(target, criteria, for_update, skip_locked)


repository = CountedLines()
for n in range(2_500):
    repository.save(
        InvoiceLine(
            id=f"L{n:05d}",
            journal=["SAL", "PUR", "BNK"][n % 3],
            state="posted" if n % 4 else "draft",
            posted_at=date(2026, 1 + n % 9, 1 + n % 28),
            amount=Decimal(n % 997) / 10,
        )
    )

posted = Criteria.model_validate(
    {
        "selection": {"field": "state", "operator": "=", "value": "posted"},
        "order": [{"field": "id"}],
        "pagination": {"limit": 500},
    }
)
```

### Page after page, each read once

```python
from sincpro_framework.data_layer.data_analysis import Direction, QueryCache

cache = QueryCache(max_rows=2_000_000)

first = cache.fetch(repository, InvoiceLine, posted)
assert (len(first), first.complete, repository.reads) == (500, False, 1)

more = cache.fetch(repository, InvoiceLine, posted, pages=2)
assert (len(more), repository.reads) == (1_000, 2)

again = cache.fetch(repository, InvoiceLine, posted, pages=2)
assert again is more and repository.reads == 2
```

### A narrower filter, with no read

```python
from sincpro_framework import exceptions

sales = cache.fetch_all(repository, InvoiceLine, posted)
assert (len(sales), sales.complete, repository.reads) == (1_875, True, 3)     # the rest, at once

september = sales.narrow({"field": "posted_at", "operator": ">=", "value": "2026-09-01"})
sal = september.narrow({"field": "journal", "operator": "=", "value": "SAL"})
assert repository.reads == 3
assert all(line["journal"] == "SAL" for line in sal.rows())

try:
    first.narrow({"field": "journal", "operator": "=", "value": "SAL"})
except exceptions.ProgrammingError:
    pass  # a frame that stopped at a page cannot tell which rows it is missing
```

Any filter of a [`Criteria`](../core/persistence/criteria.md) serves, over the columns that were read:

```python
recent_sal_or_bnk = sales.narrow(
    {
        "all": [
            {"any": [{"field": "journal", "operator": "=", "value": "SAL"}, {"field": "journal", "operator": "=", "value": "BNK"}]},
            {"negate": {"field": "posted_at", "operator": "<", "value": "2026-06-01"}},
        ]
    }
)
assert set(recent_sal_or_bnk.column("journal")) == {"SAL", "BNK"}

try:
    sales.narrow({"field": "jurnal", "operator": "=", "value": "SAL"})
except KeyError as error:
    assert "jurnal is not a column" in str(error)
```

### What was written since

What is held does not refresh by itself. Whoever writes says so:

```python
cache.invalidate(InvoiceLine)
assert cache.get(repository, InvoiceLine, posted) is None
sales = cache.fetch_all(repository, InvoiceLine, posted)
```

Over a database it can be said once, and each commit that touches that entity lets go of what was read of it:

```python
from sqlalchemy import Column, Integer
from sqlalchemy.orm import registry

from sincpro_framework.data_layer.orm import (
    Database,
    Repository,
    invalidate_on_commit,
    map_aggregates,
    template_table,
)


@dataclass
class Payment(Entity):
    cents: int = 0


mapping = registry()
map_aggregates(mapping, {Payment: template_table.entity_table("payment", mapping.metadata, Column("cents", Integer))})
database = Database("sqlite:///payments.sqlite3")
mapping.metadata.create_all(database.engine)
payments = Repository(database)
every_payment = Criteria.model_validate({"order": [{"field": "id"}]})

frames = invalidate_on_commit(database, QueryCache(), Payment)
none_yet = frames.fetch_all(payments, Payment, every_payment)
assert len(none_yet) == 0 and "cents" in none_yet.columns     # no rows, still its columns

payments.save(Payment(cents=1_000))
assert frames.get(payments, Payment, every_payment) is None
assert len(frames.fetch_all(payments, Payment, every_payment)) == 1
```

### Handed to the library that computes

There is no copy and no conversion. An amount is still a decimal on the other side:

```python
import duckdb
import polars

top = sales.sort([("amount", Direction.DESCENDING), ("id", Direction.ASCENDING)]).select(["id", "journal", "amount"])
assert top.column("amount")[0] == max(sales.column("amount"))

by_journal = polars.DataFrame(sales).group_by("journal").agg(polars.col("amount").sum()).sort("journal")
assert by_journal["amount"].sum() == sum(sales.column("amount"))

totals = duckdb.from_arrow(sales.to_arrow()).aggregate("journal, sum(amount) AS total").fetchall()
assert sum(total for _, total in totals) == sum(sales.column("amount"))

in_pandas = sales.to_arrow().to_pandas()
assert len(in_pandas) == len(sales)
```

And back:

```python
from sincpro_framework.data_layer.data_analysis import DataFrame

journals = DataFrame.from_arrow(
    duckdb.from_arrow(sales.to_arrow()).aggregate("journal, sum(amount) AS total").arrow().read_all()
)
assert set(journals.column("journal")) == {"SAL", "PUR", "BNK"}
assert dict(zip(journals.columns, journals.types))["total"] == "decimal"
```

To a client, as a file, as a stream or as JSON:

```python
import io

import pyarrow.ipc
import pyarrow.parquet

parquet = sales.to_parquet()
assert pyarrow.parquet.read_table(io.BytesIO(parquet)).num_rows == len(sales)
assert pyarrow.ipc.open_stream(sales.to_ipc()).read_all().num_rows == len(sales)
body = sales.to_json()

assert len(parquet) < len(str(body))
assert body["types"][body["columns"].index("amount")] == "decimal"
assert sales.version == cache.fetch_all(repository, InvoiceLine, posted).version
```

### A page of a million rows

A search that asks for more rows than `parquet_above` is answered as Parquet to the client that accepts it. Nothing is
written for it:

```python
from sincpro_framework.data_layer.data_analysis.export import collection_from_parquet
from sincpro_framework.ddd import ResponsePaginatedQuery, Search


class ResponseLines(ResponsePaginatedQuery):
    lines: list[InvoiceLine]


class QueryListLines(Search[InvoiceLine, ResponseLines]):
    parquet_above = 1_000_000          # the default; None: always JSON

# GET /sales/lines?criteria={"pagination":{"limit":2000000}}   Accept: application/vnd.apache.parquet
#   -> application/vnd.apache.parquet, written 5 000 records at a time from one snapshot
```

### Everything, as a file

A page at a time, never all of it in memory:

```python
from sincpro_framework.data_layer.data_analysis.export import exported, write_parquet
from sincpro_framework.ddd import ExportFormat

sink = io.BytesIO()                                          # a file, object storage, …
written = write_parquet(sink, repository, InvoiceLine, posted)   # a row group per 5 000
assert pyarrow.parquet.read_table(io.BytesIO(sink.getvalue())).num_rows == written

answer = exported(repository, InvoiceLine, posted, ExportFormat.PARQUET)   # a use case's answer
assert answer.media_type == "application/vnd.apache.parquet"
assert answer.filename == "invoiceline.parquet"
assert pyarrow.parquet.read_table(io.BytesIO(b"".join(answer))).num_rows == written
```

As one more [operation of the record](records.md), in any of the formats:

```python
from sincpro_framework.ddd import EntityReads, Export, Streamed
from sincpro_framework.entrypoints import rest


class QueryExportLines(Export[InvoiceLine, Streamed]):
    pass


@rest.get("/lines/export")               # GET /sales/lines/export?format=jsonl&criteria=…
class InvoiceLineReads(EntityReads[InvoiceLine]):
    pass
```

## Reference

### `QueryCache`

| Name | What it does |
|---|---|
| `QueryCache(max_rows=None)` | Past `max_rows`, it lets go of what was used longest ago |
| `fetch(repository, Entity, criteria, pages=1)` | That many pages in all. It reads only the ones it does not hold |
| `fetch_all(repository, Entity, criteria)` | Everything |
| `get(repository, Entity, criteria)` | What it holds, or `None`. It never reads |
| `invalidate(Entity)`, `invalidate()` | It lets go of what was read of that entity, or of everything |
| `invalidate_on_commit(database, cache, Entity)` | The same, by itself, on each commit that touched it in this process |

### `DataFrame`

| Name | What it does |
|---|---|
| `len(frame)`, `frame.columns`, `frame.types`, `frame.complete` | What it has, and whether it is everything that was asked |
| `rows()`, `column(name)` | Its values |
| `narrow(filter)`, `sort([(column, Direction.DESCENDING)])`, `select(columns)` | Another frame, without reading |
| `to_arrow()`, `DataFrame.from_arrow(table)` | To any library that speaks Arrow, and back |
| `to_parquet()`, `to_ipc()`, `to_json()` | The bytes of a file, of a stream, or a JSON with the types |
| `version` | It changes when the content does: an `ETag` |

### Exports

| Name | What it does |
|---|---|
| `Export[Entity, Streamed]`, in an [`EntityReads`](records.md) | The operation, with `criteria` and `format` |
| `ExportFormat` | `PARQUET`, `ARROW`, `JSON_LINES`, `CSV`, `EXCEL`. The last two are the ones that an [import](records.md) reads back |
| `exported(repository, Entity, criteria, format)` | The same answer, for a use case of your own |
| `write_parquet(sink, repository, Entity, criteria)` | Straight to a file or to [object storage](object-storage.md) |
| `Search.parquet_above` | From how many rows a search answers Parquet to a client that accepts it |

Arrow and Parquet need the extra `sincpro-framework[data-analysis]`. JSON lines, CSV and Excel need nothing.

## What it does not do

- **It is not a warehouse.** The rows held are in the memory of the process. Years of history, crossed with other systems,
  belong in a reporting database, and `write_parquet` is how it is fed.
- **It does not refresh what it holds.** Another process that writes is not heard. `invalidate_on_commit` hears the commits
  of this one.
- **It does not add up for you.** To add up in the database without bringing the rows, ask for a
  [grouping](../core/persistence/criteria.md).
- **A long export holds a transaction.** One of hours is work for a process in the background that writes a file, and not
  for a request.

[Implementation](../../sincpro_framework/data_layer/data_analysis/) ·
[Tests](../../tests/data_layer/data_analysis/) · [Criteria](../core/persistence/criteria.md) ·
[Record operations](records.md)
