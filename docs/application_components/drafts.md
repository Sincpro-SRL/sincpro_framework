# Drafts

A draft holds a user's working values between calls. A posted invoice, a draft invoice that
exists as a business record, and an unfinished edit in a form have different lifecycles.
Use this facility for the last case. A Feature can obtain it from `self.context.drafts()`.

<a id="ownership"></a>

## Ownership and identity

Pass a stable subject key such as `invoice:42`. The capability derives owner keys from
execution context. The default uses tenant and user. Select a session or other keys when the
workflow calls for that ownership. Shared-owner configurations need a deliberate access
policy. Missing context keys can be represented. Require identity or tenancy in the use case
when they are prerequisites.

The [context store selection](../core/context.md#store-selection) applies. A dedicated
`drafts` section can carry draft traffic separately. With process-local memory, another
process cannot read the draft. Shared storage lets requests on different replicas resolve the
same draft when they use the same owner, subject and configuration.

### Two editors update one draft

Suppose two browser tabs read the same draft version. Both submit their changes with that
version. One write wins. The other caller receives a conflict carrying the current draft.
The client can show the competing values and ask which edit to keep. Retrying the old
version cannot apply the losing edit. Expiry matters too: a tab holding a version from
before expiry cannot overwrite a newly created draft at the same subject key.

Exercise these cases with the [draft concurrency and expiry tests](../../tests/context/test_drafts.py).
For an edit that also saves an invoice, verify concurrency on the business record separately.

<a id="versioning"></a>

## Public operations

| API | Result |
|---|---|
| `save(subject, values, origin_version, expected)` | Writes working values under a new opaque draft version when the expected version matches |
| `read(subject)` | Returns the live draft or `None` |
| `discard(subject)` | Removes the live draft. A missing draft is harmless. |
| `live()` | Returns every live draft of the owner, the most recently saved first |
| `refuse_stale(draft, record)` | Refuses activation when the persisted record has changed since the draft began |

Treat draft versions as opaque equality tokens. A competing write can raise `DraftConflict`.
The business record's version protects a different boundary. A successful save renews the
draft lifetime. Expiry or discard ends that draft. A stale browser tab must not resurrect it.
The shared store can fail independently of the invoice database.

<a id="request-to-activation"></a>

## Follow an edit from HTTP to activation

1. A [REST entrypoint](../entrypoints/fastapi.md) validates a save request and establishes
   the authenticated flow. The application authorizes access to the subject.
2. The Billing Feature opens the capability under its [execution context](../core/context.md),
   supplies subject and expected draft version, and returns the assigned version. A later
   request can be served by another replica with the same shared backing.
3. A submit operation loads the draft and the current invoice. It checks access, business
   invariants and the origin version. The repository commits the accepted invoice state.
4. The host coordinates cleanup and the response. If draft storage and the repository use
   different backends, design a retry that can recover the already committed outcome if the
   process stops before discarding the working draft.

Verify isolation using two callers and two tenants, conflicts using two tabs and recovery
using a failure between commit and draft cleanup. Treat these as distinct checks.

[Draft implementation](../../sincpro_framework/context/services/drafts.py) ·
[Ownership tests](../../tests/context/test_owners.py) ·
[Concurrency, expiry and activation tests](../../tests/context/test_drafts.py) ·
[Record editor](records.md)

## Executable example: one Feature and a dedicated draft section

This example uses test identities and an in-memory store. It verifies that a REST invocation
uses the authenticated owner, that the draft section is selected for the Feature and that a
stale edit gets an HTTP conflict. It does not evaluate replica recovery. Replace the test
provider and store at composition time in a deployed host.

```python
from fastapi.testclient import TestClient

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.plugins.auth import AccessControl, Identity
from sincpro_framework.plugins.auth.server import StaticProvider
from sincpro_framework.context import StoreSection
from sincpro_framework.data_layer.store import InMemoryKeyValue
from sincpro_framework.entrypoints import FastApiGateway
from sincpro_framework.entrypoints.entrypoint.decorators import rest


class SaveInvoiceDraft(DataTransferObject):
    invoice_id: str
    note: str
    expected: int


class SavedDraft(DataTransferObject):
    version: int


billing = UseFramework("billing", log_after_execution=False)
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
class KeepInvoiceDraft(Feature):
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
client = TestClient(FastApiGateway([billing]).app())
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
