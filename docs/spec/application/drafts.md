# Drafts

A draft keeps working state between calls. A Feature accesses it through
`self.context.drafts()` or the execution facade `use_context().drafts()`. The draft capability
supplies storage, ownership, a lifetime and version checks. The use case gives the draft business
meaning and controls how it becomes a domain write.

<a id="ownership"></a>

## Ownership

The caller supplies a subject key such as `invoice:42`. The draft facility derives the owner
from context, using tenant and user by default. A use case can select explicit ownership keys,
such as `["session_id"]`, or use one of the owner policies. The framework supports a context
with missing owner values. A project that requires identity or tenancy must enforce those
requirements at its execution or access boundary.

The selected [context store](../core/execution-context.md#store-resolution) determines whether
replicas can share the draft. An explicit draft store can be passed to the facade. Without an
applicable store, the facade falls back to process-local memory.

<a id="concurrency"></a>

## Concurrency and lifetime

A version-checked write matches the revision the caller read. A stale revision raises
`DraftConflict`. A successful keep renews the draft lifetime. A caller that presents an old
revision after expiration or discard cannot recreate the draft by updating it. The store is
part of this contract: an unavailable configured shared store produces a failure to persist.

<a id="activation"></a>

## Activation

Activation belongs to the application's write operation. Load the working state and check the
business record and its permissions as they stand now. The version of a draft and the version
of the business record serve different checks. Choose the order of persistence and cleanup
from the repository's transaction semantics and the operation's retry contract.

| Behavior | Evidence |
|---|---|
| Owner is derived from context and scopes stay distinct | [Owner tests](../../../tests/context/test_owners.py) |
| Concurrent versioned changes yield one winner, with expiry and discard checks | [Draft tests](../../../tests/context/test_drafts.py) |
| Editing against a business record that changed can be refused at activation | `test_a_draft_of_a_record_someone_saved_meanwhile_is_refused_on_activation` in [draft tests](../../../tests/context/test_drafts.py) |
| An outage fails operations that promise persistence | [Outage tests](../../../tests/context/test_store_outage.py) |

[Draft API and storage reference](../../core/drafts.md) ·
[Drafts across two REST requests](../../handbook/rest-draft.md)
