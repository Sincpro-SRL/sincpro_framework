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

[Context stores](../core/context.md#store-selection) · [Transactions](../core/persistence/transactions.md) ·
[Events](events.md) · [Published contracts](../entrypoints/contracts.md)
