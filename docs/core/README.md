# Core

The Core is the part of the framework every service uses: the language of the domain, the
typed operation and its execution, the execution context, composition, failures, settings and
persistence. Domain-Driven Design says where a business decision belongs; the bus delivers typed
work to the handler that owns it; the context carries the facts of the call; persistence decides
what is stored and what commits together.

Start with [application architecture](application-architecture.md) to place business rules,
adapters, contexts and databases.

## Where to start

| If you came to... | Read |
|---|---|
| Place a rule, an adapter or a database in a new service | [Application architecture](application-architecture.md) |
| Model entities, aggregates and value objects | [Domain model](domain.md), then [money](money.md) and [language](language.md) when they apply |
| Write a use case | [Features and ApplicationServices](features.md) |
| Know exactly what happens when a DTO is dispatched | [Execution lifecycle](execution.md) |
| Pass tenant, user and correlation through nested calls and threads | [Why execution context exists](context-model.md), then [execution context](context.md) |
| Replace a dependency in a test or extend a context from another module | [Composition and extension](composition.md) |
| Run a policy around many handlers | [Interceptors](interceptors.md) |
| Answer a failure correctly on every wire | [Failures and error handlers](failures.md) |
| Configure a service per environment | [Settings](settings.md) |
| Say which entity a use case is about, so a screen offers it | [Introspection](introspection.md) |
| Persist and query aggregates | [Persistence](persistence/README.md) and the [billing repository guide](persistence/guide.md) |
| Decide what commits together | [Transactions, concurrency and recovery](persistence/transactions.md) |

## Read the architecture through one business decision

Imagine a billing service that accepts a request to post an invoice. This is a design
example. The host supplies its invoice model, permissions and posting operation.

**What does "posted" mean?** Billing owns that word and the rules for changing an invoice
into that state. A bounded context gives the rule a home: another module can refer to the
same invoice ID and still model a different responsibility, such as collecting payment.
Inside Billing, the aggregate identifies which values must agree when the change is saved.
See [domain model](domain.md).

**Who asked, and what did they ask for?** The operation's DTO carries explicit business
input, such as the invoice ID. Its execution context carries scoped facts, such as the
authenticated actor and selected tenant. A repository supplied through dependency injection
provides access to stored invoices. These have different lifetimes: the same repository
serves many calls, while a tenant selection belongs to one flow. See
[execution context](context.md#scope) and [composition](composition.md).

**Where is the decision made durable?** A Feature loads the invoice, checks whether the
caller may post it and asks the model to apply its rules. The bus routes the call. The
repository unit of work determines which changes commit together. A nested Feature call
that succeeded is still undone when the enclosing unit it joined rolls back. See
[execution](execution.md#dispatch) and [transactions](persistence/transactions.md#join-and-commit).

**What may another system observe?** An HTTP client can lose the response after commit.
A subscriber can receive a published fact more than once. Both situations concern the same
posting, but the client needs a way to recover its result and the subscriber needs a way to
recognize a repeated delivery. Follow [idempotency](../application_components/reliability/cache-idempotency.md)
for the caller and [event delivery](../application_components/events.md#record-and-publish)
for the subscriber.

```mermaid
flowchart LR
    DTO["CommandPostInvoice"] --> Bus["billing bus"]
    Ctx["Execution context: actor, tenant, correlation"] --> Bus
    Bus --> Feature["PostInvoice Feature"]
    Feature --> Invoice["Invoice aggregate: may it be posted?"]
    Feature --> Repo["Invoice repository"]
    Repo --> UoW["Unit of work: invoice and its events commit together"]
    UoW --> Events["InvoicePosted published after commit"]
```

## Find the owning specification

| Concern | Owns | Specification |
|---|---|---|
| Domain | Entities, aggregates, value objects, events and model metadata | [Domain model](domain.md), [references](references.md), [language](language.md), [money](money.md), [tenant-dependent values](by-tenant.md) |
| Application execution | DTO registration, Feature dispatch and ApplicationService orchestration | [Use cases](features.md), [execution](execution.md), [async callers](async.md) |
| Execution scope | Context propagation, providers, concurrency context and store selection | [Context model](context-model.md), [execution context specification](context.md) |
| Extension points | Dependency injection, interceptors, replacement and execution observations | [Composition](composition.md), [interceptors](interceptors.md), [execution signals](signals.md), [start](incomes.md) and [outcome](outcomes.md) observations |
| Failure | Failure taxonomy, translation and handler scope | [Failures](failures.md) |
| Settings | Typed configuration, sources, cascade and secret values | [Settings](settings.md) |
| Description | The entities a use case concerns, the operations of a context and its metamodel | [Introspection](introspection.md) |
| Persistence | Repository contracts, unit of work, model mapping, Criteria, hooks, rules, migrations and extensions | [Persistence](persistence/README.md) |
| Documentation | Page ownership, the component template and the bibliography | [Maintain the documentation](documentation.md), [industry sources](references.md#bibliography) |

## Every page in Core

| Page | Read it when |
|---|---|
| [Application architecture](application-architecture.md) | You design or review a service: its layers, dependency direction, bounded-context boundaries, file layout, processes and databases. |
| [Domain model](domain.md) | A rule must hold however the operation is invoked. |
| [Language and messages](language.md) | Text, locale or a language-dependent value is involved. |
| [Money and currency](money.md) | An amount is split, rounded or converted. |
| [Tenant-dependent domain values](by-tenant.md) | One record holds a value that differs per tenant. |
| [References](references.md) | Another context must name a record it does not own, or you need a source behind a concept. |
| [Features and ApplicationServices](features.md) | You declare a use case and its dependencies. |
| [Execution lifecycle](execution.md) | You need the exact order of steps around a handler. |
| [Async callers](async.md) | An async host calls synchronous handlers. |
| [Why execution context exists](context-model.md) | You decide whether a value belongs in the DTO, the context or a dependency. |
| [Execution context](context.md) | You open, read, store or propagate the context. |
| [Composition and extension](composition.md) | You bind, replace or extend handlers and dependencies. |
| [Interceptors](interceptors.md) | A policy applies to many operations. |
| [Execution signals](signals.md) | Something must observe every execution of the process. |
| [Execution start observations](incomes.md) | A listener reacts as an execution begins. |
| [Execution outcome observations](outcomes.md) | A listener reacts to completion or failure. |
| [Failures and error handlers](failures.md) | You classify a failure or turn it into an answer. |
| [Settings](settings.md) | You add configuration, a secret or an environment variable. |
| [Introspection](introspection.md) | A screen, a client or an agent has to know which operations a context runs and what they are about. |
| [Persistence](persistence/README.md) | You store aggregates and query them; its README lists the persistence pages. |
| [Maintain the documentation](documentation.md) | You change the framework or a page. |

A service calls its bus as Python code. Add an [application component](../application_components/README.md)
for behavior repeated across operations, or an [entrypoint](../entrypoints/README.md) when the
service meets a caller or a trigger outside the process.
