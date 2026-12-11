# Execution context and stores

Execution context carries the facts needed by code in a flow: identity, tenant, language,
correlation and other explicitly scoped values. It is available to a use case through
`self.context` and to participating infrastructure through `use_context()`.

<a id="scope"></a>

## Scope and propagation

The framework derives effective values from a tree of scopes. A bus call opens an execution
within the flow established by its caller. Nested executions get their own execution identifiers
and retain causation and correlation. Context propagation across a process boundary depends on
what the transport carries and whether the receiver can read a shared context store. When two
contexts use different stores, carried values can provide a snapshot. A handoff that supplies
only identifiers cannot recreate values absent from the receiving store.

| Behavior | Evidence |
|---|---|
| Nested calls name their parent execution | [Execution identity tests](../../../tests/context/test_executions.py) |
| Shared-store, snapshot and identifier-only handoffs have distinct behavior | [Propagation tests](../../../tests/context/test_propagation_rules.py) |
| Process/global state remains on the process store when a bus gets its own | [Shared-context tests](../../../tests/context/test_shared_context.py) |

<a id="store-resolution"></a>

## Where state lives

A Feature normally resolves context-backed facilities through its active bounded context.
Choose the backing infrastructure at composition time. A dedicated context store is a **bounded
context configuration**, while a capability can also expose its own explicitly supplied store.

| Configuration | What it scopes | When it helps |
|---|---|---|
| Process context store | Process/global state and the backing store inherited by buses without an override | One service with shared infrastructure |
| `bus.store_context_in(...)` | That bounded context's configured state and its executions, subject to the facility's storage contract | Billing requires a separate capacity, ownership or failure boundary |
| Named store section | A supported class of state, such as cache, separated from the default store | An independently provisioned or operated workload |
| Explicit capability store | The particular facade or adapter invocation that accepts it, such as `drafts(store=...)` | A capability chooses a specific backing store |

A bus override takes precedence over a process-level section for that bus. The process and global
levels stay on their process store. Identical configuration across replicas is necessary for
replicas to find the same state. A repository for business records remains a separate dependency
with its own transaction semantics.

For example, a service can keep a common backend for its process and most bounded contexts,
dedicate a store to Billing, and provision Billing drafts separately:

```python
from sincpro_framework import UseFramework
from sincpro_framework.context import store_context_in
from sincpro_framework.data_layer.store import InMemoryKeyValue

store_context_in(InMemoryKeyValue())

billing = UseFramework("billing")
billing.store_context_in(InMemoryKeyValue(), drafts=InMemoryKeyValue())
```

The three in-memory instances make selection visible in one process. For a replicated deployment,
pass provider-backed stores configured to the same destinations in every replica. The Billing
Feature can keep calling `self.context.drafts()` as the topology changes. The topology alone
supplies no database transaction, failover policy or cross-store atomicity.

For configuration examples and the supported sections, see the [context reference](../../core/context-manager.md)
and [store section tests](../../../tests/context/test_store_sections.py).

<a id="store-unavailable"></a>

## Outage behavior

With shared context storage, a process can continue reading its local context view during an
outage. State may be stale. The shared context mechanism can reconcile queued context changes
after recovery. Facilities that promise persistence or coordination, including drafts and
leases, report store unavailability. Decide which operations may proceed with a snapshot and
which must stop when their coordination store fails.

[Outage reference](../../core/context-manager.md#when-the-store-is-down) ·
[Outage tests](../../../tests/context/test_store_outage.py)
