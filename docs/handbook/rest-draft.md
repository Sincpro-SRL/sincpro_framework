# Save an invoice draft across REST requests

An invoice form needs to survive a refresh and may be edited from two browser tabs. The
application wants to retain unfinished input while applying invoice rules only when the user
submits it. This design uses a bounded context, a Feature behind REST and the draft capability.
The operation names below are examples to implement in the host.

| Step | Responsibility | Contract |
|---|---|---|
| Receive `SaveInvoiceDraft` | The REST gateway resolves the published operation, validates input and establishes the incoming call. The host chooses authentication and exposure. | [Entrypoints](../spec/entrypoints/README.md#gateway-contract) |
| Execute the Feature | The Billing bus dispatches the command. The Feature uses the current identity and tenant supplied by the flow and applies the application's access policy. | [Execution](../spec/core/execution.md#dispatch), [context](../spec/core/execution-context.md#scope) |
| Write draft state | The Feature opens the draft facade, supplies a stable subject key and passes the version seen by the editor when updating. Draft ownership comes from the current context. | [Drafts](../spec/application/drafts.md#ownership) |
| Read from a second replica | Both replicas configure Billing against the same draft backing store and use the same context identity and subject key. | [Store resolution](../spec/core/execution-context.md#store-resolution) |
| Resolve an edit conflict | A stale write raises `DraftConflict`. The host decides how the editor reloads or reconciles the draft and how the error is exposed. | [Draft conflicts](../spec/application/drafts.md#concurrency), [error handlers](../core/error-handlers.md) |
| Submit the invoice | A separate command loads the draft, validates current business rules and writes domain state through the repository. The project defines how to handle activation retries and draft cleanup. | [Activation](../spec/application/drafts.md#activation), [persistence](../spec/persistence.md) |

During local development, a process-local store can demonstrate the call path. To evaluate the
deployment, send the save and read to different replicas, try a stale revision, and interrupt
the shared store during a write. Check the owner scope with another user and another tenant.
These checks exercise different boundaries and should produce distinguishable failures.

For actual configuration, follow the [FastAPI gateway guide](../entrypoints/fastapi.md), the
[context wiring examples](../core/context-manager.md#a-redis-of-its-own-per-bounded-context) and the
[draft API examples](../core/drafts.md).
