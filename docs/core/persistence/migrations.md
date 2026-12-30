# Migrate persistent stores

A bounded context declares the migrations that belong to its store. The deployment composes the registered chains and runs them in dependency order. Keep an operation compatible with the database versions that can be active during a rolling deployment.

## Why an empty database is a weak upgrade test

Creating a table from scratch proves that the final schema can exist. An upgrade must also
transform rows written by the old application. A new required column can succeed in an empty
test and fail against existing invoices. Use representative prior-release data and check its
meaning after the migration.

Test upgrades from a populated prior release. Treat downgrade support and data restorability as separate decisions. An engine can reverse a structural change without recovering data that was deleted. Read the actual migration and recovery procedure before relying on reversal.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### Declare what each context migrates

```python
from pathlib import Path

from sqlalchemy import Column, ForeignKey, Integer, MetaData, String, Table

from sincpro_framework.data_layer.migrations import ContextMigrations, Migrations
from sincpro_framework.data_layer.orm import Database
from sincpro_framework.data_layer.orm.sqlalchemy.adapters.migrations.engine import (
    AlembicEngine,
)

database = Database("sqlite:///erp.sqlite3")

common_tables = MetaData()
partner = Table(
    "partner", common_tables, Column("id", Integer, primary_key=True), Column("name", String(80))
)

billing_tables = MetaData()
Table(
    "invoice",
    billing_tables,
    Column("id", Integer, primary_key=True),
    Column("partner_id", Integer, ForeignKey(partner.c.id)),   # another context: its column
)

common_migrations = ContextMigrations("common", Path("domains/common/entrypoints/migrations"))
common_migrations.store("main", AlembicEngine(common_tables, database))

billing_migrations = ContextMigrations("billing", Path("domains/billing/entrypoints/migrations"))
billing_migrations.store("main", AlembicEngine(billing_tables, database))

migrations = Migrations([common_migrations, billing_migrations])
```

### Write steps, move forward

```python
create_partner = migrations.revision("common", "main", "create partner")
migrations.upgrade()                 # autogenerate compares against the store as it stands

create_invoice = migrations.revision("billing", "main", "create invoice", requires=[create_partner.key])
applied = migrations.upgrade()

assert [step.message for step in applied] == ["create invoice"]
assert (migrations.chain("billing", "main").folder / create_invoice.file).exists()
```

### Column types a project declares

```python
from typing import Any

from sqlalchemy.dialects import postgresql
from sqlalchemy.types import UserDefinedType


class SearchVector(UserDefinedType):
    cache_ok = True

    def get_col_spec(self, **kw: Any) -> str:
        return "TSVECTOR"


search_engine = AlembicEngine(
    MetaData(), database, render_types={SearchVector: postgresql.TSVECTOR()}
)
```

### The timeline

```python
from sincpro_framework.data_layer.migrations import ChainState

status = migrations.status()

assert [step.message for step, applied in status.timeline] == ["create partner", "create invoice"]
assert {chain.state for chain in status.chains.values()} == {ChainState.UP_TO_DATE}
```

### Back to a point

```python
planned = migrations.downgrade_plan(to=create_partner.id)  # what it would revert; nothing runs
reverted = migrations.downgrade(to=create_partner.id)

assert planned == reverted

assert [step.message for step in reverted] == ["create invoice"]
assert migrations.status().chains["billing/main"].state == ChainState.BEHIND
migrations.upgrade()
```

### What `check` refuses

```python
assert migrations.check() == []
```

`check` answers sentences, and the command line exits with 1 when there is one. For each store that
stands on its last step it compares the tables with what the code declares: columns and their
types, indexes, keys, the defaults the store fills and the CHECK constraints. `revision` compares
the same things, so the step it writes leaves nothing for `check` to report.

A CHECK is compared by its name and by its condition. Give every CHECK a name: one without a name is
not compared, because nothing tells which one of the store it is. An
`Enum(..., native_enum=False, create_constraint=True)` brings one, and a new value of the
enumeration changes its condition:

```python
from sqlalchemy import CheckConstraint, Enum


def order_tables(*states: str, total: str = "total") -> MetaData:
    metadata = MetaData()
    Table(
        "purchase_order",
        metadata,
        Column("id", Integer, primary_key=True),
        Column(total, Integer, CheckConstraint(f"{total} >= 0", name="ck_order_total"), nullable=False),
        Column("state", Enum(*states, name="ck_order_state", native_enum=False, create_constraint=True)),
    )
    return metadata


def purchases(tables: MetaData) -> Migrations:
    context = ContextMigrations("purchases", Path("domains/purchases/entrypoints/migrations"))
    context.store("main", AlembicEngine(tables, database))
    return Migrations([context])


orders = purchases(order_tables("draft", "done"))
orders.revision("purchases", "main", "create purchase order")
orders.upgrade()

orders = purchases(order_tables("draft", "done", "void"))
assert orders.check() == [
    "purchases/main: constraint ck_order_state of purchase_order is not the one declared"
]
orders.revision("purchases", "main", "an order may be void")
orders.upgrade()
assert orders.check() == []
```

A default the store has and nobody declares is not reported. A step that adds a NOT NULL column
gives a value to the rows there are, and it stays in the store.

### Read a step before it runs

`revision` writes what it compares, and a rename compares as a column that is gone and another that
is new. `migrations.warnings(step)` reads the body, runs nothing and says what stands out: a table or
a column it drops, a possible rename, a NOT NULL column that a table with rows would refuse. The
command line prints them after `revision` and in `upgrade --plan`.

```python
orders = purchases(order_tables("draft", "done", "void", total="amount"))
renamed = orders.revision("purchases", "main", "total is amount")

assert orders.warnings(renamed) == [
    "adds purchase_order.amount NOT NULL without a server_default: it fails when the table has rows",
    "drops column purchase_order.total with everything it holds",
    "drops purchase_order.total and adds purchase_order.amount: when it is a rename, "
    "alter_column(new_column_name=...) preserves what the column holds",
]
```

They are warnings: nothing is refused for them. Edit the body, then `hash` records it.

### An applied step is never edited

The manifest holds the checksum of every body, and `hash` renews it after an edit. It is of what the
body does: neither `make format` nor the version of Python changes it, so a service moves to another
Python with the steps it has.

Each store remembers the checksum a step had when it ran there. When a body was edited afterwards —
hashed again on a machine whose store had not applied it — that store refuses the next `upgrade`, and
`check` reports it:

```python
import pytest

from sincpro_framework.data_layer.migrations import MigrationRefused

body = migrations.chain("billing", "main").folder / create_invoice.file
original = body.read_text()
body.write_text(original.replace("sqlalchemy.Integer()", "sqlalchemy.BigInteger()"))
migrations.hash(offline=True)

with pytest.raises(MigrationRefused, match="was applied with another body"):
    migrations.upgrade()
```

There are three ways out: put the body back and write a new step, rebuild the store, or, when
someone looked at the store and it already holds what the step leads to, `resolve <context> <store>
--at <step>`, which records the bodies this code has.

```python
body.write_text(original)
migrations.hash(offline=True)
assert migrations.check() == []
```

### A stored field whose formula changed

A field with `@compute` is computed when its record is saved, so the rows already stored keep what the
earlier formula answered. Read them page by page and save each page: a save computes every record and
writes only the rows that changed. Run it once, after the release that brings the new formula.

```python
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import Numeric
from sqlalchemy.orm import registry

from sincpro_framework.data_layer.orm import Repository, map_aggregates, template_table
from sincpro_framework.ddd import Entity, compute


@dataclass
class Quote(Entity):
    amount: Decimal = Decimal("0")
    total: Decimal = Decimal("0")

    @compute(lambda quote: quote.total, depends=lambda quote: quote.amount)
    def total_of(self) -> Decimal:
        return self.amount * Decimal("1.13")          # it was the amount alone


quote_tables = MetaData()
quote = template_table.entity_table(
    "quote", quote_tables, Column("amount", Numeric(18, 2)), Column("total", Numeric(18, 2))
)
map_aggregates(registry(), {Quote: quote})
quote_tables.create_all(database.engine)
quotes = Repository(database)
quotes.save(Quote(id="q-1", amount=Decimal("100")))
with database.engine.begin() as connection:           # as the earlier release stored it
    connection.execute(quote.update().values(total=quote.c.amount))

for page in quotes.stream(Quote):
    quotes.save(page)

assert quotes.get(Quote, "q-1").total == Decimal("113")
```

### Another store: write its engine

An engine reads and records where its store stands, runs and reverts one step, and writes the body of
a new one. The rest is optional: `drift` lets `check` compare the store with the code, `checksums` and
`record_checksums` let it notice a body edited after it ran, and `warnings` reads a body before it runs.

```python
import json

from sincpro_framework.data_layer.migrations import Chain, MigrationEngine, Position, Step


class JsonFileEngine(MigrationEngine):
    name = "json-file"
    transactional = False                      # a failure part-way leaves the store dirty

    def __init__(self, path: Path) -> None:
        self.path = path

    def _read(self) -> dict:
        return json.loads(self.path.read_text()) if self.path.exists() else {}

    def position(self, chain: Chain) -> Position:
        raw = self._read().get(chain.key, {"head": None, "dirty": False})
        return Position(raw["head"], raw["dirty"])

    def record(self, chain: Chain, position: Position) -> None:
        state = self._read()
        state[chain.key] = {"head": position.head, "dirty": position.dirty}
        self.path.write_text(json.dumps(state))

    def apply(self, chain: Chain, step: Step) -> None:
        body = json.loads((chain.folder / step.file).read_text())   # a step's body, by its chain
        ...                                                         # run body["up"] on the store
        self.record(chain, Position(step.id))

    def revert(self, chain: Chain, step: Step) -> None:
        ...                                                         # run its "down"
        self.record(chain, Position(step.parent))

    def scaffold(self, chain: Chain, step: Step) -> Path:
        chain.folder.mkdir(parents=True, exist_ok=True)
        body = chain.folder / f"{step.id}.json"
        body.write_text(json.dumps({"message": step.message, "up": [], "down": []}))
        return body


chat_migrations = ContextMigrations("chat", Path("domains/chat/entrypoints/migrations"))
chat_migrations.store("messages", JsonFileEngine(Path("chat-store.json")))
migrations = Migrations([common_migrations, billing_migrations, chat_migrations])

migrations.revision("chat", "messages", "create inbox")
assert [step.message for step in migrations.upgrade()] == ["create inbox"]
```

### A database that already has its tables

```python
from sincpro_framework.data_layer.orm import JsonText

catalog_tables = MetaData()
Table(
    "dataset",
    catalog_tables,
    Column("id", Integer, primary_key=True),
    Column("columns", JsonText()),
)

existing = Database("sqlite:///existing.sqlite3")    # as the old chain left it
catalog_tables.create_all(existing.engine)
with existing.engine.begin() as connection:
    connection.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32))")
    connection.exec_driver_sql("INSERT INTO alembic_version VALUES ('3f2a9c1d7b4e')")
```

```python
catalog_folder = Path("domains/catalog/entrypoints/migrations")

scratch = ContextMigrations("catalog", catalog_folder)
scratch.store("main", AlembicEngine(catalog_tables, Database("sqlite:///empty.sqlite3")))
baseline = Migrations([scratch]).revision("catalog", "main", "catalog baseline")
```

```python
catalog_migrations = ContextMigrations("catalog", catalog_folder)
catalog_migrations.store("main", AlembicEngine(catalog_tables, existing))
migrations = Migrations(
    [common_migrations, billing_migrations, chat_migrations, catalog_migrations]
)
assert migrations.status().chains["catalog/main"].state == ChainState.BEHIND

adopted = migrations.adopt("catalog", "main")

assert adopted.id == baseline.id
assert migrations.check() == []
```

```python
with existing.engine.begin() as connection:
    connection.exec_driver_sql("DROP TABLE alembic_version")
```

### A database per tenant

```python
from sincpro_framework.data_layer.migrations import command_line
from sincpro_framework.plugins.tenancy import Tenancy, Tenant, TenantStatus
from sincpro_framework.plugins.tenancy.adapters.memory import InMemoryTenantCatalog

ledger_tables = MetaData()
Table("entry", ledger_tables, Column("id", Integer, primary_key=True), Column("amount", Integer))
databases = {one: Database(f"sqlite:///{one}.sqlite3") for one in ("acme", "globex", "newco")}

def ledger_migrations_of(tenant: Tenant) -> Migrations:        # one tenant's, on its database
    ledger = ContextMigrations("ledger", Path("domains/ledger/entrypoints/migrations"))
    ledger.store("main", AlembicEngine(ledger_tables, databases[tenant.id]))
    return Migrations([ledger])

ledger_migrations_of(Tenant("acme")).revision("ledger", "main", "create entry")  # written once

tenancy = Tenancy(catalog=InMemoryTenantCatalog.of("acme", "globex"))
tenant_migrations = tenancy.migrations(ledger_migrations_of)
tenant_migrations.upgrade()     # every active tenant: {"acme": TenantMigration(applied=…), …}
tenant_migrations.status()      # where each one stands

tenancy.put_tenant(Tenant("newco", status=TenantStatus.PROVISIONING))
tenant_migrations.upgrade(tenants=["newco"], status=TenantStatus.PROVISIONING)  # being set up

if __name__ == "__main__":
    raise SystemExit(command_line(migrations, tenants=tenant_migrations))
```

## Why it works this way

- **One transaction per step.** A run that stops at the fourth step leaves the first three applied,
  and the next `upgrade` goes on from there. A transaction over the whole run would hold every lock
  until the last step ends.
- **Nothing is reverted on its own.** A step that failed stops the run where it is; whether to go back
  or to fix it forward depends on the data, and a person decides.
- **The store remembers what it applied.** The code can be rewritten after a release; only the
  store knows which body ran on it.
- **PostgreSQL is asked how it writes a condition.** It stores `total BETWEEN 1 AND 5` as two
  comparisons, so the declared CHECK is given to a temporary table and read back; the table never
  outlives the comparison. SQLite keeps the text, and on any other database only the names of the
  constraints are compared.

## Common problems

| What you see | What it means |
| --- | --- |
| `constraint … is not the one declared`, always | Two CHECKs of one table share a name, or a step wrote another condition: open the last step that names it |
| `was applied with another body` | See [An applied step is never edited](#an-applied-step-is-never-edited) |
| `is ahead` | The store stands on a step of a newer release or of another branch: downgrade with that release, or `resolve` it |
| `is dirty` | A step failed part-way on a store without transactional changes: clean up what it left, then `resolve` |
