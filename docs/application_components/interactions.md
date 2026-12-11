# Interactions

An interaction is a stateful application component that a client drives through several
operations. A payment review, checkout or collaborative decision can expose start, read
and command operations over the same state. The project defines the state, the declared
operations and the policy for opening or joining it.

| Concern | Application decision |
|---|---|
| Owner and sharing | Whether data belongs to a caller, tenant or other configured context keys |
| Version and turns | What a stale command may do and how competing commands serialize |
| Idempotent call identity | How a repeated operation identifies its original attempt |
| Presence and timers | Which participants and scheduled transitions affect the workflow |
| Business commit | Which actions write domain state and how the repository makes that write consistent |
| Recovery and expiration | Lifetime, release and cleanup of expired work |

Interaction state can use its own context-store section. Presence, state version and
repository aggregate version speak about different objects. A multi-user workflow should
check both command-level contention and the database race on the records being changed.

Bind the component through a [resource](../entrypoints/resources.md) when clients require a
public transport. A [pipeline](pipelines.md) fits a server-owned sequence. A [draft](drafts.md)
fits retained input without a multi-operation protocol.

<a id="review-flow"></a>

## Design a review flow

Consider two reviewers opening the same payment. The application must decide whether
both can participate and what state they may share. Declare the owner scope and the join
policy. Treat the interaction's current version as the version of the review state seen by
the client. Keep the payment's status and version in the domain repository.

When the first reviewer approves, the operation can call the Feature that performs the
domain write. That Feature checks the payment and commits the business state. If the second
reviewer sends a stale interaction version, use the declared concurrency policy to decide
whether the operation is rejected or eligible for merging. Approval itself still has to
satisfy the payment's domain conditions. Treat any gap between the commit of the business
write and persistence of interaction state as a separate recovery boundary.

| Verify | Test evidence |
|---|---|
| Two clients using the same owner share state and a stale edit is rejected under the configured version policy | [Ownership and stale-version tests](../../tests/interactions/test_interactions.py) |
| Replicas sharing a store take turns, and a signal produced on one can be read on the other | [Shared-store runtime tests](../../tests/interactions/test_interaction_runtime.py) |
| Tenant-owned interactions and signals remain addressed by their owner | [Storage isolation tests](../../tests/interactions/test_interaction_storage.py) |
| REST exposes the intended operations and related notices | [REST interaction tests](../../tests/interactions/test_interactions_over_rest.py) |

[Interaction implementation](../../sincpro_framework/interactions/) ·
[Interaction tests](../../tests/interactions/)
