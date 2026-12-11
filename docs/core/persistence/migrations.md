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
from sincpro_framework.data_layer.orm import AlembicEngine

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

### CI: `check` and `hash`

```python
assert migrations.check() == []
```

### Another store: write its engine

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
from sincpro_framework.tenancy import InMemoryTenantCatalog, Tenancy, Tenant, TenantStatus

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

## Proposed work

The issue tracks gaps in schema drift detection and generated migration review, including CHECK constraints, defaults and enum changes. When upgrading a populated database, compare the resulting schema and stored values against the expectations of the new release. [Issue #396](https://github.com/Sincpro-SRL/sincpro_framework/issues/396)
