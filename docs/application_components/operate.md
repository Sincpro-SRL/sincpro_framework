# Verify a composed service

A deployable service is a set of compatible contracts between the runtime, providers and its
clients. The following exercises separate the framework's ownership from the guarantees the
deployment must demonstrate.

| Scenario | Exercise | Evidence to retain |
|---|---|---|
| A read is visible only within one company | Use two companies, call list, count, groups and detail by ID, and compare the authorized scope of each | Request identity, selected company, operation result and policy test |
| A payment is retried after a lost response | Run the write twice with the same operation identity and key. Lose the response after commit. | Both responses or recovery outcome, persisted records and one business effect |
| A process stops after a repository commit | Stop before delivery to the external consumer, restart and run recovery. Repeat with a lost settlement response. | Persisted fact, publisher attempts and consumer's effect count |
| Two replicas edit the same working draft | Save using the same expected version on different replicas. Disconnect the shared backing before a third write. | One winning version and a distinct store outage result |
| An old client uses a new server | Reuse a previously exported contract and run representative calls against the upgrade | Contract diff and documented compatibility requirement |

A test can use memory implementations to verify domain rules and failure handling. Use your
production database and broker for their locking, settlement and failover contracts.
Test the access boundary through the same gateway and authentication provider a caller uses.

## Diagnose a missing invoice edit

A user saves an edit, refreshes the form and sees the old values. Start by identifying which
operation supplied the values on refresh. Reading the posted invoice and reading its working
draft answer different questions. A successful draft save leaves the posted invoice unchanged.

| Observation | What to inspect next |
|---|---|
| The save returned a conflict | Compare the submitted draft version with the current draft returned by the conflict. Two tabs may have edited the same subject. |
| The save succeeded, but a draft read on another replica finds nothing | Compare the tenant, owner keys and subject on both calls, then inspect the configured drafts store and expiry. Process-local storage cannot carry the edit across replicas. |
| The draft is visible, but activation refuses it | Compare the draft's origin version with the current invoice. Another operation may have committed a change after editing began. |
| The invoice changed, but the client saw a failure | Inspect the committed business record before repeating the command. Draft cleanup and the HTTP response can fail after the business transaction commits. |

Use the [draft lifecycle](drafts.md#request-to-activation) to locate the responsible operation
and the [store selection rules](../core/context.md#store-selection) to trace its backing.

[Context stores](../core/context.md#store-selection) · [Transactions](../core/persistence/transactions.md) ·
[Events](events.md) · [Published contracts](../entrypoints/contracts.md)
