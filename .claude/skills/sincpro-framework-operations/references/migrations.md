# Migrations

Deep doc in the framework repo: `docs/core/persistence/migrations.md` (every block there runs as a
test). This page stands alone.

`sincpro_framework.data_layer.migrations` orchestrates the chains of every context and store into one timeline.
It is opt-in twice: a project may migrate however it likes and never import it, or use it and plug
its own engine into any store. The core needs no database; Alembic for SQL is `[migrations]`.

## Where things live

```
domains/<bounded_context>/infrastructure/tables.py        # the context's MetaData
domains/<bounded_context>/entrypoints/migrations/
  __init__.py              # BoundedContextMigrations("<bounded_context>", Path(__file__).parent)
  meta_migration.json      # written by the framework — never by hand
  main/                    # one folder of step bodies per store
entrypoints/migrations.py  # the composition root: every context, and the command line
```

## Declare

```python
# domains/billing/entrypoints/migrations/__init__.py
from pathlib import Path

from sincpro_framework.data_layer.migrations import BoundedContextMigrations
from sincpro_framework.data_layer.orm.sqlalchemy.adapters.migrations.engine import (
    AlembicEngine,
)

billing_migrations = BoundedContextMigrations("billing", Path(__file__).parent)
billing_migrations.store("main", AlembicEngine(billing_tables, database))   # MetaData, Database

# entrypoints/migrations.py
from sincpro_framework.data_layer.migrations import Migrations, command_line

migrations = Migrations([common_migrations, billing_migrations])
if __name__ == "__main__":
    raise SystemExit(command_line(migrations))
```

- The folder is `Path(__file__).parent`, so it never depends on where the command runs. A
  relative path read from another directory finds no `meta_migration.json` and silently sees a
  context with no steps.
- Each store is one **chain**, storing its own position in the store itself — for Alembic, the
  table `alembic_version__<bounded_context>__<store>` (plus `<that>_dirty` on SQLite/MySQL). Context and
  store names must fit that name in 63 characters.
- `Migrations` refuses a context registered twice and two contexts sharing one folder.
- `AlembicEngine(metadata, database, render_types=None)`: `metadata` is the context's own
  `MetaData`; only its tables are compared, so contexts can share one database.
- A foreign key into another context names that context's column (`ForeignKey(partner.c.id)`), not
  the string `"partner.id"`.

## Makefile / command line

```
python -m myapp.entrypoints.migrations upgrade|status|revision <ctx> <store> -m "…"|hash|downgrade --to <id>|check|resolve <ctx> <store> [--at <id>]|adopt <ctx> <store>
```

`--plan` on `upgrade`/`downgrade` answers what would run, running nothing. Exit code 0 when done,
1 when refused, failed, or `check` found a problem — so `make` stops. The system is down while it
migrates — there are no locks: `make migrate` once, then `make run`. Set
`SINCPRO_FRAMEWORK_LOG_LEVEL=INFO` for one line per step.

## Writing a step

`revision` (gives a UUIDv7 id, autogenerates the body) → read and adjust → `hash` (prints the steps
it approved) → `upgrade`. `requires` names steps of other chains that must run first
(`bounded_context/store/id`).

- **A step body imports only `sqlalchemy` and `alembic`** — never the project's models or types,
  which change while the step must run as written. A `TypeDecorator` is written as the type it
  stores on the store's engine (`JsonText` → `sa.Text()`; `TypedJson` → `postgresql.JSONB(...)` on
  Postgres, `sa.JSON(...)` elsewhere); a type with no `impl` is mapped with `render_types`.
- `upgrade`/`downgrade` refuse a body that changed since it was hashed; `hash` refuses an applied
  step. An applied step is never edited — a new step changes what it did. Each store remembers the
  checksum a step had when it ran there: a body edited later, and hashed where it was not applied,
  is refused by the next `upgrade` of that store and reported by `check`. The ways out: put the body
  back and write a new step, rebuild the store, or `resolve <ctx> <store> --at <step>` when someone
  looked and the store already holds what the step leads to.
- `migrations.warnings(step)` — printed by `revision` and by `upgrade --plan` — says what stands out
  in a body: a table or a column it drops, a possible rename (`alter_column(new_column_name=...)`
  preserves the data), a NOT NULL column with no `server_default`. Nothing is refused for it.
- Give every CHECK a name: one without a name is not compared.
- Autogenerate needs the store on the chain's last step (`upgrade` first). A table removed from the
  `MetaData` is not dropped for you — write the drop in the step.
- The checksum is of what a Python body does, not its layout: `make format` does not invalidate it,
  nor does running the service on another version of Python.
- Large backfills are **Commands on the bus**, run as a job — not steps. After the formula of a
  `@compute` field changes, `for page in repository.stream(Invoice): repository.save(page)` computes
  every stored row again and writes only the ones that changed.

## The timeline

Every chain merged: a step goes after what it `requires`, and among the steps free to go the oldest
id goes first. `status()` gives each chain a `ChainState`: `UP_TO_DATE`, `BEHIND` (upgrade applies),
`AHEAD` (refused — downgrade with the newer release, or `resolve`), `DIRTY` (a step on a
non-transactional store failed part-way — refused until `resolve`).

```python
status = migrations.status()
assert {chain.state for chain in status.chains.values()} == {ChainState.UP_TO_DATE}
```

## When a step fails

The run stops at the failing step (`MigrationFailed`): what ran before stays, nothing after runs,
nothing is reverted. A transactional store stays where it was — fix the step, `upgrade` again. A
non-transactional one (`transactional = False`; Alembic on SQLite/MySQL) is left `DIRTY`: undo what
the step left half done, `resolve <ctx> <store> --at <the step before it>` (or `--at` the failed
step if it landed whole), then `upgrade`.

## Back to a point

```python
migrations.downgrade_plan(to=step.id)    # what it would revert; nothing runs
migrations.downgrade(to=step.id)         # reverts every later applied step, newest first
```

`downgrade --to` puts the whole system back to a step that is applied (`base` reverts every step;
any id may be given by its unique start, as `status` prints it). A step created
`irreversible=True` refuses the downgrade before anything runs (its revert would lose data) —
restore the backup instead. `upgrade_plan`/`downgrade_plan` (`--plan`) answer before running.

## CI: `check` and `hash`

```python
assert migrations.check() == []
```

`check` refuses a step body edited since it was hashed or since a store applied it; a non-linear
chain; a store the code does not register; an unknown/circular `requires`; and, for an up-to-date
store, drift: columns, types, indexes, keys, the defaults that are declared and the named CHECK
constraints, with the values of an `Enum(native_enum=False, create_constraint=True)`. A default the
store has and nobody declares is what a step left for the rows there were: it is not reported.

## Another store

An engine is one abstract class (`MigrationEngine`): `position`, `record`, `apply`, `revert`,
`scaffold`, and `transactional`; optional, `drift`, `checksums` with `record_checksums` (what each
step's body was when it ran) and `warnings`. A store without transactional DDL declares
`transactional = False` and never retries on its own.

## A database that already has its tables — `adopt`

1. Write the baseline against an **empty** store (autogenerate compares with the store as it stands).
2. Register the context on its real database (it is *behind*); `adopt` records it on the chain's last
   step once the engine reports no drift. Then `check`.
3. Drop the old tool's version table once every database is adopted.

## Guidelines

- A step never imports domain or ORM models.
- Prefer rolling forward; mark `irreversible` when a revert would lose data.
- A store that cannot change in place rebuilds and switches an alias.
