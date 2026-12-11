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

[Interaction implementation](../../sincpro_framework/interactions/) ·
[Interaction tests](../../tests/interactions/)
