# Why execution context exists

Imagine two requests running the same invoice lookup at the same time. One comes from
Ana in tenant A, the other from Luis in tenant B. The handler and repository can be the
same objects for both requests. A single mutable “current tenant” on either object would
let one request change what the other sees. Passing the tenant, actor, language and trace
identity into every helper would make each helper responsible for forwarding them.

An **execution context** associates these facts with the logical call that owns them.
The **runtime** executes code and manages the active call. Context is information that
code can read during that execution. A **bounded context** answers a separate design
question: which part of the business owns the meaning of a concept such as an invoice?
One Billing bounded context can serve thousands of execution contexts.

## Local scope and distributed propagation solve different problems

Within a Python application, a context variable lets the same expression resolve to the
value active for the current execution. Entering a nested scope can change that binding;
restoring the previous binding lets the caller resume with its own view. Python documents
this mechanism for concurrent code in [Context Variables](https://docs.python.org/3/library/contextvars.html).

Across a network, the receiver has its own runtime. Something must carry enough information
to connect the two executions. Distributed tracing illustrates the principle: the sender
injects identifying information into a carrier and the receiver extracts it. The resulting
trace links work done in different services. [OpenTelemetry context propagation](https://opentelemetry.io/docs/concepts/context-propagation/)

## How Sincpro applies those ideas

Sincpro binds the current context-tree node to a Python context variable. A node gives
the call a place in a hierarchy, so a nested operation can inherit facts while acquiring
its own execution identity. A Feature reads its effective scope through `self.context`.
The tree and its storage are framework choices built on the local binding mechanism.
[Tree implementation](../../sincpro_framework/context/infrastructure/tree.py) ·
[Tree tests](../../tests/context/test_tree.py)

When work leaves the process, the deployment determines what the receiver can recover.
Two replicas using the same backing can resolve a reference to stored nodes. A receiver
with different backing may receive a snapshot of permitted values. An identifier on its
own can correlate logs even if the referenced values are unavailable. Choose the strategy
by asking what the receiver must actually read to do its job.
[Propagation specification](context.md#propagation)

## Decide where a value belongs

| Value in the invoice example | Where it belongs | Why |
|---|---|---|
| Invoice ID supplied for lookup | Input DTO | It identifies what the caller is asking for. |
| Effective tenant for this call | Validated execution context | Nested operations need the same scope. Access policy determines what that tenant may read. |
| Invoice repository | Registered dependency | Its lifecycle follows application composition. |
| Posted invoice | Domain repository | Its lifetime and commit rules belong to Billing. |
| Unfinished form values | Draft facility with an owner and a store | They survive an individual call and have their own expiry and version. |

To implement the lookup, start with [opening a scope and calling a Feature](context.md#open-a-scope-and-call-a-feature).
For a replicated deployment, follow [store selection](context.md#store-selection).
To investigate an unexpected tenant or missing draft, use the
[scope and store diagnostics](context.md#diagnose-a-scope-or-store-mismatch).
