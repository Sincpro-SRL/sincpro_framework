# Read models for analysis

An analysis derives from a repository query and the declared model. A cached query can retain fetched pages, complete a result and derive a narrower result where supported. Exports hand the materialized data to external tools.

## What does a partial result establish?

A client that has fetched one page knows something about those rows. It cannot infer a total over all matching rows from that page alone. Before deriving a narrower analysis locally, determine which rows the cached query actually covers. Reuse is sound only when the retained data can answer the new question.

Preserve the source query's caller scope and invalidation requirements when reusing a cached result. A cached or exported analytical dataset has its own freshness and access contract.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### The rows

```python
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sincpro_framework.ddd import Criteria, Entity

from sincpro_framework.data_layer.repositories import MemoryRepository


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

```python
cache.invalidate(InvoiceLine)
assert cache.get(repository, InvoiceLine, posted) is None
sales = cache.fetch_all(repository, InvoiceLine, posted)
```

```python
from sqlalchemy import Column, Integer
from sqlalchemy.orm import registry

from sincpro_framework.data_layer.orm import (

    Database,

    Repository,

    map_aggregates,

    template_table,

)
from sincpro_framework.data_layer.orm import invalidate_on_commit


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

### Handed on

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

```python
from sincpro_framework.data_layer.data_analysis import DataFrame

journals = DataFrame.from_arrow(
    duckdb.from_arrow(sales.to_arrow()).aggregate("journal, sum(amount) AS total").arrow().read_all()
)
assert set(journals.column("journal")) == {"SAL", "PUR", "BNK"}
assert dict(zip(journals.columns, journals.types))["total"] == "decimal"
```

```python
import io

import pyarrow.ipc
import pyarrow.parquet

parquet = sales.to_parquet()
assert pyarrow.parquet.read_table(io.BytesIO(parquet)).num_rows == len(sales)
assert pyarrow.ipc.open_stream(sales.to_ipc()).read_all().num_rows == len(sales)
stream = sales.to_ipc()
body = sales.to_json()

assert len(parquet) < len(str(body))
assert body["types"][body["columns"].index("amount")] == "decimal"
assert sales.version == cache.fetch_all(repository, InvoiceLine, posted).version
```

### A large page, as Parquet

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

```python
from sincpro_framework.ddd import EntityReads, Export, Streamed
from sincpro_framework.entrypoints import rest


class QueryExportLines(Export[InvoiceLine, Streamed]):
    pass


@rest.get("/lines/export")               # GET /sales/lines/export?format=jsonl&criteria=…
class InvoiceLineReads(EntityReads[InvoiceLine]):
    pass
```
