# `EntityEdits[T]`

## 1. What it is for

A form's whole life over one entity: save a draft, save, discard, find it again, delete, and a
trash (archive, restore, purge) — and every read `EntityReads` answers, so one Feature serves the
form. Not for a write with an intent of its own (ship an order): that is a Command of the
context, its own Feature.

## 2. What the project writes

```python
class CommandEditOrder(Edit[Order, ResponseOrder]): pass
class CommandDeleteOrder(Delete[Order]): pass


@sales.feature([QueryGetOrder, CommandEditOrder, CommandDeleteOrder])
@rest.resource("/orders")
class OrderEdits(EntityEdits[Order]):
    def deleting(self, record: Order) -> None:
        self.stock.free(record.lines)
```

## 3. What it gets

Every read of `EntityReads`, and:

| DTO base | Role | What it does |
|---|---|---|
| `Edit[T, R]` | `edit` | `action`: `save_draft` (nothing stored), `save` the record, `discard` the draft — `version` guards |
| `Delete[T]` | `delete` | removes the record, drops the caller's draft |
| `Archive[T]` / `Restore[T]` | `archive` / `restore` | out of every list and back; a read by its id finds it either way (`ArchivableMixin`) |
| `Purge[T]` | `purge` | deletes for good what was archived before `older_than` — a cron's |

`Delete`, `Archive`, `Restore` and `Purge` are `DryRunnable`: `dry_run=True` answers what would
happen.

## 4. Its REST resource

`PATCH /orders/{id}` (edit — a new record under an id the client mints), `DELETE /orders/{id}`,
`POST /orders/{id}/archive`, `POST /orders/{id}/restore`, `POST /orders/purge`, beside the reads.

## 5. Its events and notices

The record records its own events as it is saved; a deletion, an archive and a restore record
`EntityDeleted`, `EntityArchived`, `EntityRestored`. Drafts live where the context is saved
(`use_context().drafts()`).

## 6. What to override

| Method | When |
|---|---|
| `change` | how the form's values are put on the record |
| `deleting` / `archiving` / `restoring` | what goes with the record: stock freed, files dropped |
| `purgeable` | which archived records a purge takes |
| `drafts_by` | drafts per user (default) or per session |

Not to override: `edit`, `save`, `execute` — the version check and the draft's life are the point.

## 7. The trace of one request

```text
PATCH /sales/orders/0192… {"action":"save","values":{…},"version":7}
  -> CommandEditOrder              {id} from the path
  -> OrderEdits.edit -> save       the stored record at version 7 — else 409
                                   change() puts the values; before_save, @check run
  <- ResponseOrder                 the record at version 8; the caller's draft dropped
```

## 8. What `find_problems` checks

As `EntityReads`: `api.find_problems()` for derived paths.
