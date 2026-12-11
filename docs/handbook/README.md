# Understanding a Sincpro service

Start with an operation such as applying a payment. A caller supplies a command with the
identifiers and amounts involved. The service runs a use case with an execution identity, a
resolved caller and the dependencies configured for its bounded context. Domain rules determine
whether the payment can be applied. The repository owns the database work. A gateway turns the
result into the caller's response.

```mermaid
flowchart LR
    Input["Direct call, gateway or trigger"] --> Bus["Bounded context bus"]
    Bus --> UseCase["Feature or ApplicationService"]
    Context["Execution context"] --> UseCase
    UseCase --> Domain["Domain behavior"]
    UseCase --> Repository["Repository / business data"]
    UseCase --> Facility["Optional application capability"]
    Facility --> Store["Context or capability store"]
```

## Three meanings of context

| Term | Identifies | Example |
|---|---|---|
| Bounded context | A boundary of the domain model and its use cases | Billing owns invoice rules and operations |
| Execution context | The scope of a particular call and its parent flow | Caller, tenant, language, correlation and causation |
| Context store | Backing infrastructure for shared context state and selected facilities | A Redis instance assigned to Billing |

A bounded context can have a database for invoices and a context store for drafts, coordination
and execution state. These stores have different lifecycles and failure semantics even when a
deployment places them behind shared infrastructure. See [execution context](../spec/core/execution-context.md)
and [persistence](../spec/persistence.md).

## Who owns each decision

| Decision | Owner |
|---|---|
| Whether a paid invoice may be voided | Domain rule |
| Which operation receives a command and which work it coordinates | Use case and bus registration |
| Which identity, tenant and correlation a call carries | Entrypoint and execution context |
| Whether that identity may perform the operation | The application's authorization policy |
| Which records commit atomically | Repository, transaction and use-case boundary |
| How to recover a draft after a browser closes | Draft capability and its configured store |
| Which URL, verb and status an HTTP caller sees | REST declaration and gateway |

## Read a project in execution order

Find the bounded-context composition and its dependencies. Find the command and its registered
Feature or ApplicationService. Then follow its domain calls and repository operations. Check the
entrypoint last for transport-specific inputs, exposure and error rendering. For incident
diagnosis, enter through the reported operation and correlation identifier and follow the same
chain.

Follow [a draft across two REST requests](rest-draft.md) for a concrete example. Use the
[specification index](../spec/README.md) when checking a guarantee or modifying the framework.
