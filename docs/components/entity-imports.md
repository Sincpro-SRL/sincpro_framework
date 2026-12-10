# `EntityImports[T]`

## 1. What it is for

Many records of one entity from a file — CSV, JSON, Excel —, their references resolved by name or
external key, checked as a save would check them, written in batches. Use it for a migration, a
spreadsheet, Odoo's external ids. The way back is `Export` (`EntityReads`).

## 2. What the project writes

```python
class CommandImportOrders(Import[Order, ResponseImport]): pass            # the file in the command
class CommandImportOrdersUpload(ImportUpload[Order, ResponseImport]): pass   # the file by upload id


@sales.feature([CommandImportOrders, CommandImportOrdersUpload])
@rest.resource("/orders")
class OrderImports(EntityImports[Order]):
    pass
```

## 3. What it gets

| DTO base | Role | What it does |
|---|---|---|
| `Import[T, R]` | `command` | the file read, each row a record, references resolved, written batch by batch in one unit of work; `dry_run=True` judges everything and writes nothing. Its file is `bytes`: on the bus only (a console, a loader, a test) |
| `ImportUpload[T, R]` | `command` | the same, the file named by an upload id — what travels over HTTP |

## 4. Its REST resource

`ImportUpload` is an action of the resource: `POST /orders/import-orders-upload` (its name, as no
table names an import) — or a route of its own, `@rest.post("/orders/import")` on the DTO. The file
is uploaded first and named by its id. `Import` carries bytes and stays off JSON wires.

## 5. Its events and notices

Each record saved records what its entity records; external keys are stored beside it
(`ExternalKey`).

## 6. What to override

| Method | When |
|---|---|
| `rows` | a format of the project's own |
| `records` | a column named otherwise than the field |
| `resolve` | how a key finds its record |
| `build` | a record built differently |

Not to override: `import_records` — batches, savepoints and the per-row fallback are its job.

## 7. The trace of one request

```text
POST /sales/orders/import-orders-upload {"upload": "<upload id>"}
  -> rows -> records -> resolve -> build     every row judged before anything is written
  -> write_batch (one savepoint) — on a refusal, write_each: the rest still land
  <- ResponseImport                created, changed, refused — each row with its reason
```

## 8. What `find_problems` checks

As `EntityReads`.
