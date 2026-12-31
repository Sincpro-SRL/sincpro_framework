# Drafts

A draft is what somebody typed in a form and has not saved yet, stored outside of the browser. It has an owner, a
version and an end. It is not the record: nobody else sees it, and no rule is asked of it.

## The problem: the invoice of forty lines that a phone call erased

An accountant has been typing an invoice for twenty minutes. The phone rings, the browser is closed, and the forty
lines are gone. If the form is saved by itself, the next problem comes: the same person has it open on two screens,
and the second one to save erases what the first had.

Saving the invoice half written, with a state that says "draft", is not the way out. The table then has to accept
invoices with no customer, and every list, every total and every report has to remember to leave them out.

## The engineering concept

- **A draft and a record are two things.** One is of whoever is typing, may be wrong and disappears. The other is of
  the company and keeps its rules. An invoice that the business calls "draft" is a record.
- **[Optimistic lock](https://martinfowler.com/eaaCatalog/optimisticOfflineLock.html)**: whoever saves says which
  version they read. If it is no longer that one, they are told and nothing is erased. It is what HTTP does with an
  [`ETag` and `If-Match`](https://www.rfc-editor.org/rfc/rfc9110#name-if-match).

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| The storage of the browser | `localStorage` | Nothing to build in the server. It does not follow the person to another device, and stays on a shared computer |
| The record with a state | A row in the table of invoices | One place. The rules of the record have to accept what is incomplete |
| Everything is saved as it is typed | Each key is a real change | There is no button to press. There is no way to leave without having changed something |
| A table of drafts for each form | JSON, with the user | It works. Each module writes its own, with its own idea of two tabs |

## How Sincpro does it, and why

- **It is in the store of the [context](../core/context.md#store-selection).** Memory, Redis or a table, the same that
  has the session. It can have one of its own, `drafts=`. Any replica reads it.
- **Whose it is comes from the call and never from the caller.** By default, of the user within the company. Nobody
  reads the draft of another by writing the same key.
- **Two versions guard it.** The one of the draft stops two tabs from erasing each other. The one that the record had
  when the draft was started stops it from being saved over what somebody else changed meanwhile.
- **It ends by itself.** Each save renews its life. One that nobody touches disappears.
- **A project hardly ever writes this.** The [operations of a record](records.md) do it: an `Edit` with
  `EditAction.SAVE_DRAFT` stores the draft, and with `EditAction.SAVE` it makes the record and discards it.

```mermaid
sequenceDiagram
    participant One as First tab
    participant Two as Second tab
    participant Drafts
    One->>Drafts: read: version 4
    Two->>Drafts: read: version 4
    One->>Drafts: save, expected 4
    Drafts-->>One: version 9
    Two->>Drafts: save, expected 4
    Drafts-->>Two: DraftConflict, and the draft that is there now
    Note over Two: the person chooses which one stays
```

## Executable example

### Store it, and find it again

```python
from dataclasses import dataclass

from sincpro_framework import BoundedContext
from sincpro_framework.context import DraftConflict, Owner, use_context
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Entity, apply_values, exceptions, refuse_stale


@dataclass
class Invoice(Entity):
    customer: str = ""
    note: str = ""


sales = BoundedContext("sales", log_after_execution=False)
invoices = MemoryRepository(Invoice(id="42", customer="acme"))
subject = "invoice:42"

with sales.context({"tenant_id": "acme", "user_id": "ana"}):
    started = invoices.get(Invoice, "42")
    first = use_context().drafts().save(
        subject, {"note": "Call on Monday"}, origin_version=started.version, expected=0
    )

with sales.context({"tenant_id": "acme", "user_id": "ana"}):          # tomorrow, another device
    assert use_context().drafts().read(subject).values == {"note": "Call on Monday"}

with sales.context({"tenant_id": "acme", "user_id": "bob"}):          # somebody else
    assert use_context().drafts().read(subject) is None
```

### Two tabs, one draft

```python
with sales.context({"tenant_id": "acme", "user_id": "ana"}):
    drafts = use_context().drafts()
    second = drafts.save(subject, {"note": "Paid"}, started.version, expected=first.version)
    try:
        drafts.save(subject, {"note": "An old tab"}, started.version, expected=first.version)
        raise AssertionError("the old tab erased the other one")
    except DraftConflict as conflict:
        assert conflict.current == second.version
```

### From the draft to the record

The record is read again. If somebody stored it after the draft was started, it is refused, and the person decides:

```python
with sales.context({"tenant_id": "acme", "user_id": "ana"}):
    drafts = use_context().drafts()
    draft = drafts.read(subject)
    invoice = invoices.get(Invoice, "42")
    refuse_stale(draft, invoice)
    apply_values(invoice, draft.values)
    invoices.save(invoice)
    drafts.discard(subject)

assert invoices.get(Invoice, "42").note == "Paid"

try:
    refuse_stale(draft, invoices.get(Invoice, "42"))              # the same draft, once more
    raise AssertionError("it was saved over a newer invoice")
except exceptions.StaleAggregate:
    pass
```

### A draft that five people edit

```python
with sales.context({"tenant_id": "acme", "user_id": "ana"}):
    shared = use_context().drafts(by=Owner.BY_TENANT)
    shared.save("budget:2027", {"total": 100}, origin_version=0, expected=0)

with sales.context({"tenant_id": "acme", "user_id": "bob"}):
    assert use_context().drafts(by=Owner.BY_TENANT).read("budget:2027").values == {"total": 100}
```

### Over HTTP, with a store of its own

The conflict is a 409, and each user has their own:

```python
from fastapi.testclient import TestClient

from sincpro_framework import DataTransferObject, Feature, BoundedContext
from sincpro_framework.plugins.auth import AccessControl, Identity
from sincpro_framework.plugins.auth.server.adapters.static_tokens import StaticProvider
from sincpro_framework.context import StoreSection
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.entrypoints import RestGateway, rest


class SaveInvoiceDraft(DataTransferObject):
    invoice_id: str
    note: str
    expected: int


class SavedDraft(DataTransferObject):
    version: int


billing = BoundedContext("billing", log_after_execution=False)
billing_store = InMemoryKeyValue()
draft_store = InMemoryKeyValue()
billing.store_context_in(billing_store, drafts=draft_store)

access = AccessControl(
    providers=[
        StaticProvider({"ana-token": Identity.user("ana"), "bob-token": Identity.user("bob")})
    ]
)


@billing.feature(SaveInvoiceDraft)
@access.authenticated
@rest.post("/invoices/{invoice_id}/draft")
class StoreInvoiceDraft(Feature):
    def execute(self, dto: SaveInvoiceDraft) -> SavedDraft:
        assert self.context.store_in_use(section=StoreSection.DRAFTS).key_value_store() is draft_store
        # A real edit would look up the invoice, check its row policy and use its version.
        draft = self.context.drafts().save(
            subject=f"invoice:{dto.invoice_id}",
            values={"note": dto.note},
            origin_version=1,
            expected=dto.expected,
        )
        return SavedDraft(version=draft.version)


access.on(billing)
client = TestClient(RestGateway([billing]).app())
path = "/billing/invoices/42/draft"
ana_headers = {"authorization": "Bearer ana-token"}
bob_headers = {"authorization": "Bearer bob-token"}

first = client.post(path, headers=ana_headers, json={"note": "Follow up", "expected": 0})
assert first.status_code == 200
version = first.json()["version"]

revised = client.post(path, headers=ana_headers, json={"note": "Sent", "expected": version})
assert revised.status_code == 200
assert revised.json()["version"] != version

conflict = client.post(path, headers=ana_headers, json={"note": "Old tab", "expected": version})
assert conflict.status_code == 409

separate = client.post(path, headers=bob_headers, json={"note": "Bob's notes", "expected": 0})
assert separate.status_code == 200
```

## Reference

<a id="versioning"></a>

### The drafts of an owner

| Name | What it does |
|---|---|
| `use_context().drafts()`, or `self.context.drafts()` in a Feature | The drafts of this user, in this company |
| `use_context().drafts(by=...)` | Of another owner, by exactly those keys of the context: `["session_id"]` a session, `[*Owner.BY_TENANT, "pos_id"]` a point of sale of the company, `Owner.BY_TENANT` everybody in it, `()` everybody |
| `save(subject, values, origin_version, expected)` | Stores the values under a new version. `expected` is the version that was read, `0` when there was none |
| `read(subject)` | The draft, or `None` |
| `discard(subject)` | It is no longer there. A tab that still has it cannot bring it back |
| `live()`, `subjects()` | All of the ones this owner has, the last saved first |
| `refuse_stale(draft, record)`, from `sincpro_framework.ddd` | Raises `StaleAggregate` if the record changed since the draft was started |

`version` is an opaque number, not a count. It does not repeat for a subject, not even after a discard, so an old tab
never wins. A conflict says the version that is there now, `conflict.current`.

<a id="ownership"></a>

### Whose it is, and for how long

| Question | Answer |
|---|---|
| Who may read it? | Whoever has the same values in the keys of `by`. A key that the context does not have counts as empty, so a service with no users has one draft for each subject. If it must not, the use case demands the user |
| How long does it last? | The `entry_ttl` of the store, 7 days by default, from the last save |
| Where is it? | Where `sales.store_context_in(store, drafts=other)` says. In memory, only this process sees it |

## What it does not do

- **It is not a lock.** Two people can type at the same time. The second to save is told.
- **It judges nothing.** The values are what was typed. The [rules](../core/persistence/rules.md) are asked when it
  becomes a record.
<a id="request-to-activation"></a>
- **Saving the record and discarding the draft are two writes**, in two stores. If the process stops between them the
  draft stays, and using it again is refused because the record is newer.
- **It does not merge.** What to do with two versions is decided by a person, or by the use case.

[Implementation](../../sincpro_framework/context/services/drafts.py) ·
[Whose it is](../../sincpro_framework/context/domain/owner.py) · [Tests](../../tests/context/test_drafts.py) ·
[Record operations](records.md)
