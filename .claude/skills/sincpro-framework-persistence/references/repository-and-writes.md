# Repository, tables and writes

## Tables and the repository

The table is declared once, in infrastructure. `entity_table` adds the four `Entity` columns
(`id`, `created_at`, `updated_at`, `version`); `map_aggregates` ties each class to its table,
turns `version` into SQLAlchemy's `version_id_col` (the stale-write check) and infers relations
from the foreign keys. Calling it twice changes nothing.

```python
from sqlalchemy import Column, ForeignKey, Integer, Text
from sqlalchemy.orm import registry
from sincpro_framework.data_layer.orm import Database, Repository, map_aggregates, template_table

billing = registry()
customer_table = template_table.entity_table(
    "customer", billing.metadata,
    Column("name", Text, nullable=False),
    Column("email", Text),
    *template_table.archive_columns(),                       # for ArchivableMixin
)
invoice_table = template_table.entity_table(
    "invoice", billing.metadata,
    Column("number", Text, nullable=False, unique=True),
    Column("customer_id", Text, ForeignKey("customer.id"), nullable=False),
    Column("total", Integer, nullable=False),
    Column("state", Text, nullable=False),
)


def apply_mappings() -> None:
    map_aggregates(billing, {Customer: customer_table, Invoice: invoice_table})


database = Database("postgresql+psycopg://…")   # one per bounded context
repository = Repository(database)              # add_dependency("repository", repository)
```

Call `apply_mappings()` when the bus is built (from `config_<ctx>_framework`), not on import:
nothing imports `tables.py` on its own, and an unmapped class fails on its first read with
SQLAlchemy's `NoInspectionAvailable`.

A table that predates the convention maps its own column names onto the `Entity` attributes:
`map_aggregates(reg, {Dataset: dataset_table}, properties={Dataset: {"id": dataset_table.c.dataset_id}})`.

`Database(url, echo=False, logger=None, actor=None, enforce_foreign_keys=False, **engine_options)`:

- `engine_options` go straight to `create_engine` (`pool_size=10, pool_pre_ping=True`); the
  framework picks no driver and no pool.
- `actor` answers who is writing, for `AuditedMixin`:
  `Database(url, actor=lambda: billing.current_context().get("user_id"))`. Read on every flush.
- `enforce_foreign_keys=True` makes SQLite refuse orphans as Postgres does (tests).
- Every statement is logged at DEBUG (as `sincpro_framework.sql`, or to `logger`), gets a span when
  tracing is on, and every failure goes to the error tracker when a Sentry/GlitchTip DSN is set.
  Parameter values never reach a log, a span or a report.
- `database.before_flush(run)`, `after_flush`, `after_commit`, `after_rollback` take
  `run(session)` and see every write through that database. `after_commit` is the moment the
  data is final.

## Writing

`save` inserts a new aggregate and updates a stored one — the aggregate says which by its
`version` (`0` is never stored). It takes one aggregate, a list, or a page; a batch is one flush.

```python
repository.save(luis)                       # luis.version == 1 after
repository.save([Invoice(number="F-001", …), Invoice(number="F-002", …)])

first = repository.get_by(Invoice, number="F-001")
first.state = "posted"
repository.save(first)                      # UPDATE … WHERE version = 1 → version 2
```

**`save` writes the aggregate whole.** A to-many tied by a foreign key is written by its root:
its children get the root's key and are inserted or updated with it, and an **assignment over a
whole reading** settles the children that reading saw and the root no longer holds, as the
relation declares: `orphans=Orphans.DELETE` deletes them, `Orphans.DETACH` sets their key to NULL,
and **with nothing declared the write is refused** (`ProgrammingError` naming the relation).
`remove(root)` follows the same declaration: a root with children under a silent relation is
refused — delete them first, or declare it. A reference (`owned=False`) is left to its foreign
key. Inside `context()` an assignment over an unread relation reads it first.

```python
with self.repository.context() as unit:
    workspace = unit.get_by(Workspace, code=dto.code)
    workspace.repositories = [CodeRepository(name=n) for n in dto.names]   # the set, now
    unit.save(workspace)                     # new ones inserted, previous ones deleted
```

A relation that was only read — whole, paged or filtered — never deletes; an assignment with no
whole reading behind it (a page, a filter, outside `context()`) saves and logs a warning. A child
another transaction added after the read is never an orphan. Move a child between roots in one
call, `save([old_root, new_root])`. `owned=False` makes a reference to another aggregate, never
written nor removed; `orphans=Orphans.DELETE`/`Orphans.DETACH` overrides the key column.

`updated_at` is stamped and `version` raised by the adapter; the caller does neither.
`save` is not a merge: an aggregate built by hand with an id that already exists is a
`DuplicateAggregate`, not an update.

**A stale write is refused.** Two requests read the same row; the second to save loses instead of
silently overwriting.

```python
from sincpro_framework.ddd import exceptions

mine = repository.get(Invoice, first.id)
theirs = repository.get(Invoice, first.id)
mine.total = 110
repository.save(mine)
theirs.total = 999
try:
    repository.save(theirs)
except exceptions.StaleAggregate:
    ...                                      # read again, decide again
```

What the engine refuses, in the layer's own words — catch these, never a driver exception:

| Raised | When | Retry? |
|---|---|---|
| `StaleAggregate` | a newer `version` in the row | yes, on a fresh read |
| `DuplicateAggregate` | a unique value or id already taken | no |
| `ConstraintViolation` | a missing referenced row, an empty value, a check | no — the write is wrong |
| `TransactionConflict` | serialization failure, deadlock | yes, on a fresh read |
| `TimedOut` | `nowait` on a held row, a statement past `timeout` | no — the bound was yours |

The record in hand still answers after any of them — read in the block, as it was read; handed to
it, as you had it, its changes still to be saved; new, new again — so name it in the message, or
correct it and save it again. The unit of work does not go on: a refused write undid it, and the
next call in the block raises `ProgrammingError`. What may be refused goes in
`with unit.savepoint():`, undone alone.

Every gateway already maps these, do not remap them by hand: `InvalidCriteria` → 400 (kind `invalid`), `ConstraintViolation` → 422 (kind `domain`),
the three conflicts → 409, `TimedOut` → 503 (kind `unavailable`).

`repository.retrying(work, attempts=3, wait=0.05)` re-runs a callable on `StaleAggregate` or `TransactionConflict` when it
lost a race, with a doubling wait, and re-raises the last failure. The callable must read again:

```python
def post() -> ResponsePostInvoice:
    with self.repository.context() as unit:
        invoice = unit.get(Invoice, dto.invoice_id)     # fresh read on every attempt
        invoice.post()
        unit.save(invoice)
        return ResponsePostInvoice(invoice_id=invoice.id)

return self.repository.retrying(post)
```

**Removing and archiving.**

```python
repository.remove(temporary)                # DELETE; takes records, never ids; a stale copy is refused
repository.archive(luis)                    # ArchivableMixin only: stamps archived_at, leaves the row in place
```

`archive` on an aggregate without `ArchivableMixin` raises `ProgrammingError`. A list (`search`,
`count`, a to-many relation) leaves archived rows out unless its criteria asks —
`Criteria(archived=Archived.ONLY | INCLUDED)`, or a selection naming `archived_at`. A read by
identity always finds one: `get`, `browse`, `Get`/`GetMany`, a to-one relation
(`docs/core/persistence/access.md`).

## A unit of work

Outside a block each call opens its own session and commits. `repository.context()` gives one
session and one transaction for a block: everything commits together, or nothing if the block
raises. Nesting reuses the session in play; a narrowed repository stays narrowed inside. The
repository handed to the block, used after it, goes on as the outer one: each call commits on its
own.

```python
with repository.context() as unit:
    posted = unit.get_by(Invoice, number="F-002")
    posted.state = "posted"
    unit.save(posted)
    unit.save(Invoice(number="F-004", customer_id=ana.id, total=75))
```

**Configured where it begins**: `context(isolation=Isolation.SERIALIZABLE)`, `context(read_only=True)`
(every write refused), `context(timeout=5.0)` (Postgres), `context(engine={...})` (SQLAlchemy's
`execution_options`, as they come). A level the engine lacks is refused; SQLite runs every level
as `serializable`. A nested block that asks for other options is refused, and so is `retrying`
inside a block — call it around the `context()`.

**The default is `Writes.SAVED`.** A commit discards tracked changes that never reached `save`
and warns about them. `context(writes=Writes.CHANGED)` opts into committing session-tracked
changes without save hooks or cascade. Explicit `flush()` and `session` are deliberate escape
hatches; always `save` when aggregate rules must run.

Repositories holding the **same Database instance** join the unit of work in play, even when
a child Feature uses its own repository attribute. `separate=True` opens an independent
transaction; it does not join the outer rollback and needs an appropriate connection pool.
This is not a transaction spanning different databases.

Only inside the block:

- relations load lazily on first touch (outside, only what a `specification` named);
- `for_update=True` on `get` / `get_by` / `one` / `first` / `search` locks **the rows handed over
  and no other** until the block commits — `first` one, `search` its page, with a `grouping` the
  first `limit` of each group. A held row is waited for; `skip_locked=True` passes over it,
  `nowait=True` raises `TimedOut` at once — never both (ignored on SQLite; refused outside a block
  and inside a preview). The record comes as its row is then, even when the block had read it before;
  changed in the block and not saved, it is `StaleAggregate`;
- `unit.after_commit(fn)` / `unit.after_rollback(fn)`: what runs once **this** transaction
  committed or was undone — where a Feature publishes. Dropped with a savepoint that rolls back;
  a raising callback is logged, the rest still run;
- `unit.session` is SQLAlchemy whole — joins, windows, raw SQL — in the same transaction;
  `unit.flush()`, `unit.commit()` (long jobs: each batch durable on its own) and
  `with unit.savepoint():` (one part fails alone).

```python
with self.repository.context(isolation=Isolation.SERIALIZABLE) as unit:
    account = unit.get(Account, dto.account_id)
    account.withdraw(dto.amount)                 # the rule lives on the aggregate
    unit.save(account)
    def publish_recorded() -> None:
      for event in account.pull_events():
        self.publisher.publish(event)

    unit.after_commit(publish_recorded)
```

A callback exception is logged after the commit; a crash before it runs loses the publish. The
same thing in one line is the repository's own option: `Repository(database, hooks,
publish_on_commit=publisher)` hands every `DeliverableEventMixin` event a write recorded to the
publisher once it committed, and — with the events mapped by `event_table` / `map_events` —
stamps each stored row with `delivered_at` or `delivery["last_error"]`, so what never went out is
a criteria (`sincpro-framework-domain-events`).

## Writes past the aggregate

Two doors skip the aggregate's machinery on purpose — use them only where there is no rule to
enforce:

```python
repository.upsert(rates, on=("currency",))                       # insert or overwrite by a unique key
repository.upsert(rates, on=("currency",), update=("per_usd",))  # overwrite only these
done = repository.upsert(rates, on=("currency",))                # done.written, done.skipped
count = repository.update_all(Session, Criteria(selection=expired), {"state": "closed"})
count = repository.remove_all(Session, Criteria(selection=expired))
taken = repository.update_all(Show, in_stock, {"available": Increment(-1)})   # 1 sold, 0 sold out
```

- `upsert`: answers `Upserted(written, skipped)`; the key must be unique in the table; no
  version check; `before_save`/`after_save` run, `before_create`/`before_update` do not; the
  records handed in are not refreshed; Postgres and SQLite only.
- `update_all`/`remove_all`: one statement — one per table for a class a module extends —, the
  count back; no hooks, no cascade, no change
  tracking; `version` raised and `updated_at` stamped; scope and archived apply as in a read; a
  page or a condition the aggregate cannot answer is **refused** (it would widen the write).
- `Increment(by)` (`sincpro_framework.ddd`) adds to what each row holds inside the `UPDATE`: the
  counter many buyers move at once — stock, seats, a quota. Guard it with its condition
  (`available > 0`) and read the count back: 1 sold, 0 sold out. No read sits between two buyers,
  so it never loses a race the way read-change-`save` does on one hot row; the double applies it
  the same way. Seats as rows: `first(Seat, free, for_update=True, skip_locked=True)`. Holds that
  expire: one `update_all` from a cron or `Poll`. Recipe: `docs/core/persistence/transactions.md`,
  "Stock under contention".
- A child a root owns is written by `save(root)` — never reach for these to rebuild children.

## Reading

The short questions:

```python
from sincpro_framework.ddd import Condition, Criteria

repository.get(Invoice, invoice_id)                # one or None
repository.get_by(Invoice, number="F-001")         # natural key; two matches → ProgrammingError
repository.browse(Invoices, [id_3, id_1])          # by ids, in the order given, missing skipped
repository.exists(Invoice, Criteria(selection=Condition(field="number", value="F-001")))
repository.count(Invoice).value                    # Count(value, exact)
repository.pluck(Invoice, "number")                # one column of the whole result set
repository.distinct(Invoice, "state")
repository.first(Invoices, criteria)               # or None
repository.one(Invoices, criteria)                 # exactly one: none AggregateNotFound (404), two ProgrammingError
unit.get_by(Invoice, True, number="F-7")           # for_update=True: claimed until the unit of work ends
```

`search` answers **one page** (50 rows by default). The rest of the surface — `search`,
`fetch_all`, `stream`, `measures`, `group_by`, `pivot`, `export`, `explain`, `statement`/`run` —
is `sincpro-framework-criteria`.

**Multi-tenant narrowing.** `narrowed(criteria)` hands out a repository that can only see — and
only write — what the criteria allows; a write outside it raises `ProgrammingError`, and an
aggregate that cannot answer the scope is refused rather than read wide:

```python
anas_books = repository.narrowed(Criteria(selection=Condition(field="customer_id", value=ana.id)))
anas_books.count(Invoice).value
```

## The abstraction and the test double

`sincpro_framework.ddd.IRepository` is the aggregate read/write port. `Analyzes`, `WritesInBulk`
and `Transacts` are separate capabilities; accepting the base port does not promise them.
`sincpro_framework.data_layer.orm.Repository` implements the SQL capabilities and adds `context`,
`narrowed`, `retrying`, `statement`/`run`, `pivot`, `export`, `explain`.

`AggregateRepository[T](repository, T)` binds one model: `get(id)`, `search(criteria)`,
`save(aggregate)`. Use `orm.DatabaseAggregateRepository[T]` for a bound SQL view, not a new
custom repository class for every aggregate. Consult `repository.capabilities` before
relying on `row_locks`, `skip_locked`, `nowait`, `savepoints` or `percentiles`.

`MemoryRepository(*records, hooks=None, actor=None)` implements the abstract surface over a dict:
version check, `updated_at`/actor stamping, archived rows left out of a list, hooks, and the unit
of work — `context()` commits or puts everything back, `for_update` holds a row until it ends,
`after_commit` waits for it. Hooks are keyword-only there (`MemoryRepository(hooks=billing_hooks)`);
passing them positionally is refused. What starts with a database:

- A relation is the attribute the record holds: nothing resolves it by its key, and a data filter
  that hides the record it points at does not empty it (on SQL `order.customer` is `None`).
- Groups cross no relation: `customer.country` is refused by name.

```python
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.test_environment.unit import override_dependencies


def test_registering_a_customer_stores_it():
    in_memory = MemoryRepository()
    with override_dependencies(billing, repository=in_memory):
        answer = billing(CommandRegisterCustomer(name="Eva"), ResponseRegisterCustomer)
    assert in_memory.get(Customer, answer.customer_id).name == "Eva"
```

It hands back the record it holds, not a copy: outside a `context()`, a change without `save` is
visible to the test and lost in production. To exercise a stale write, hold `copy.deepcopy(...)` of two reads. What
only a database proves — a unique index, a foreign key, a lock, a missing column — needs the real
one (SQLite in tests is enough for most).
