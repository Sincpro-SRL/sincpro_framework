# Recipe: preview a record before saving — computed fields, `apply_values`, `PreviewEntity`

Use it when a form needs the server to answer "what does this record become?" before a save:
totals as lines are typed, a new record's defaults, which fields appear for these values.

## 1. Declare what the entity computes (optional)

```python
from sincpro_framework.ddd import Entity, compute, warn_form

@dataclass
class Invoice(Entity):
    partner_id: str
    lines: list[InvoiceLine] = field(default_factory=list)
    discount: Decimal = Decimal("0")
    subtotal: Decimal = Decimal("0")
    total: Decimal = Decimal("0")

    @compute(lambda i: i.subtotal, depends=lambda i: i.lines)
    def subtotal_of(self) -> Decimal:
        return sum((l.qty * l.price for l in self.lines), Decimal("0"))

    @compute(lambda i: i.total, depends=lambda i: [i.subtotal, i.discount])
    def total_of(self) -> Decimal:
        if self.subtotal and self.discount > self.subtotal * Decimal("0.10"):
            warn_form("a discount above 10% needs approval", field="discount")
        return self.subtotal - self.discount
```

The decorated method is the entity's own. Declaration order does not matter: they run in
dependency order. A cycle, a field computed twice or an unknown name is refused when the class
is read. `editable=True` proposes a value only when a change reaches it (a form's `onchange`) and
never on save. Rules over the entity's fields are `@check` methods — recipe
[rules.md](rules.md).
**`save` computes every field that is not editable, then every check, before the `before_save`
hooks** — the lines first, then the record — so stored = previewed, in memory and in SQL. **A save
never reads**: a computation over a relation not held whole (not loaded, cut by a specification,
assigned blind) is skipped and retains its stored value, and what reads it computes from that.
Never read → silent; cut or blind → a warning names the field and says to read the relation whole
(inside `context()`, or a specification that does not filter it). **A key given anew names another
record**: after `sale.customer_id = "c2"`, the customer in hand computes and judges nothing, and a
warning says so — assign it beside its key (`sale.customer = c2`), or read `sale.customer` again
inside `context()`; an `Edit` reads it by itself. The held lines are computed either way. An entity with no computations is not looked into. `upsert` computes and judges what its
row alone decides; `upsert`, `update_all` and `remove_all` refuse what a rule they cannot judge reads
([rules.md](rules.md)).

## 2. Expose the preview on the entity's reads

```python
from sincpro_framework.ddd import PreviewEntity, ResponsePreviewEntity, EntityReads

class ResponsePreviewInvoice(ResponsePreviewEntity): pass
class QueryPreviewInvoice(PreviewEntity[Invoice, ResponsePreviewInvoice]): pass

@billing.feature([QueryGetInvoice, QueryPreviewInvoice])
class InvoiceReads(EntityReads[Invoice]):
    pass
```

| Call | Answer |
|---|---|
| `QueryPreviewInvoice()` | the new-record form: every default, the states, `values` whole |
| `QueryPreviewInvoice(values={...}, changed=["lines"])` | the totals the typed lines make |
| `QueryPreviewInvoice(id=x, values={"discount": "50"}, changed=["discount"])` | `{"total": "83.00"}`, the stored invoice untouched |

`ResponsePreviewEntity`: `values` (what differs from what the form sent, JSON), `states` (each field's
`readonly`/`required`/`visible` evaluated over the new record; a list of lines carries each line's
in `items`, in order), `warnings` (each with `field` and `path`).

A line warns from its own computation and the warning lands on that line — `recompute` runs each
owned record knowing its place, so the domain never passes an index:

```python
def amount_of(self) -> Decimal:                       # SaleLine
    if self.price < self.cost:
        warn_form("price below cost", field="price")     # → field "lines", path ("lines", "0192…", "price")
    return self.qty * self.price
```

A line with an identity is named by it — the same key an `InvalidValue` points at
(`#/values/lines/0192…/price`), `changed` names (`lines.0192….qty`) and the line's states are keyed
by — so a screen marks errors and warnings with one rule; a line that is a plain value, by its
position in the list the form sent.

## 3. A form that is not always saved: `Edit`

The preview stored as the caller's draft, saved or discarded when the form says so, is the built-in
`Edit` + `EntityEdits` ([edits.md](edits.md)) — no hand-written Command needed.

## 4. A hand-written edit Command reuses the same pieces

```python
invoice = self.repository.get(dto.id)
apply_values(invoice, dto.values)          # values read as each field's type, hints refuse nothing
self.repository.save(invoice)        # computations recomputed, before_save hooks, version check
```

## 5. Lines a form sends

- A new line comes without the order's key: `apply_values` fills `order_id` from the mapping (an
  echoed stale key is replaced). A class no table was mapped for says no key: send it.
- An edited line comes with its `id` and is updated in place; an `id` the order does not hold is a new
  line built under it.
- The list is every line there is, however many: a line it no longer has is an orphan. Declare
  `TableRelation.foreign_key(OrderLine, identified_by="order_id", orphans=Orphans.DELETE)` (or
  `DETACH`), or the save is refused.
- Another aggregate is changed by its key (`product_id`); the record it names now is read before
  anything is computed ([document-form.md](document-form.md)).

## Mistakes to avoid

- **Writing inside a preview.** Every store write, numbering `take`, session flush, `text(...)`
  that is not one plain read (a `WITH … UPDATE`, two statements, `FOR UPDATE`) and locking read
  (`for_update`) raises `ProgrammingError` inside `read_only()`. Reads inside a preview do not
  autoflush: changes a unit of work holds pending are not seen, and are written at its commit. Number the document in the Command that saves it;
  show `"/"` before. A bare `ThreadPoolExecutor` does not carry the guard: use `ContextExecutor`.
- **Assigning `id` or `version` from a form.** `apply_values` refuses framework fields, and a
  preview never answers them. A line may carry its `id`: it is the line the order already
  holds, edited in place, so its row is updated — read the lines first (inside `context()`); an
  `id` the order does not hold is a new line built under it (the form mints it, UUID v7). Lines without ids over lines never read replace
  them, exactly as `order.lines = [...]` does — blind, so the save retains the totals and warns.
- **Computing in a hook instead of a computation.** A `before_save` hook runs on save only; the
  preview would not show it. A value a form must see comes from `@compute`.
- **A computation with side effects.** `by` reads the record and answers a value: no repository,
  no event publishing, no remote call. Use `warn_form(...)` to tell the form something.
- **Mutating a line record in `by`.** The preview works on a copy of every record inside the
  aggregate, so nothing leaks into a store; but a computation answers a value, it does not
  rewrite the lines.
- **Expecting every relation in a preview.** The stored record is read with `DEFAULT_READING`, the
  relations its computations and checks declare, at any depth, and the lists the form sent. Any other
  is left out of the answer: nobody read it, so nothing is said of it.
- **Expecting a preview's `Decimal` at the column's scale.** Nothing rounds it; a computation
  that must match `Numeric(12, 2)` quantizes its own result.
- **Previewing by saving and rolling back.** Refused by the guard, and wrong: locks, numbers,
  hooks, events.
