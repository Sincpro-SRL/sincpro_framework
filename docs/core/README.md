# Core

The Core defines the language of the application and the execution contract. DDD identifies
where business decisions belong. The bus delivers typed work to the appropriate application
handler. Context supplies scoped execution facts. Persistence defines how domain state is
mapped, queried and committed.

Start with [application architecture](application-architecture.md) to place business rules, adapters, contexts and databases.

## Read the architecture through one business decision

Imagine a billing service that accepts a request to post an invoice. This is a design
example. The host supplies its invoice model, permissions and posting operation.

**What does “posted” mean?** Billing owns that word and the rules for changing an invoice
into that state. A bounded context gives the rule a home: another module can refer to the
same invoice ID and still model a different responsibility, such as collecting payment.
Inside Billing, the aggregate identifies which values must agree when the change is saved.
See [domain model](domain.md).

**Who asked, and what did they ask for?** The operation's DTO carries explicit business
input, such as the invoice ID. Its execution context carries scoped facts, such as the
authenticated actor and selected tenant. A repository supplied through dependency injection
provides access to stored invoices. These have different lifetimes. The same repository
can serve many calls; a tenant selection belongs to a particular flow. See
[execution context](context.md#scope) and [composition](composition.md).

**Where is the decision made durable?** A Feature loads the invoice, checks whether the
caller may post it and asks the model to apply its rules. The bus routes the call. The
repository unit of work determines which changes commit together. A successful nested
Feature call can still be followed by rollback of the enclosing unit. See
[execution](execution.md#dispatch) and [transactions](persistence/transactions.md#join-and-commit).

**What may another system observe?** An HTTP client can lose the response after commit.
A subscriber can receive a published fact more than once. Both situations concern the same
posting, but the client needs a way to recover its result and the subscriber needs a way to
recognize a repeated delivery. Follow [idempotency](../application_components/reliability/cache-idempotency.md)
for the caller and [event delivery](../application_components/events.md#record-and-publish)
for the subscriber.

## Find the owning specification

| Concern | Owns | Specification |
|---|---|---|
| Domain | Entities, aggregates, value objects, events and model metadata | [Domain model](domain.md), [references](references.md), [language](language.md) |
| Application execution | DTO registration, Feature dispatch and ApplicationService orchestration | [Use cases](features.md), [execution](execution.md) |
| Execution scope | Context propagation, providers, concurrency context and store selection | [Context model](context-model.md), [execution context specification](context.md), [async callers](async.md) |
| Extension points | Dependency injection, interceptors, replacement and execution observations | [Composition](composition.md), [interceptors](interceptors.md), [execution signals](signals.md) |
| Failure | Failure taxonomy, translation and handler scope | [Failures](failures.md) |
| Settings | Typed configuration, sources, cascade and secret values | [Settings](settings.md) |
| Persistence | Repository contracts, unit of work, model mapping and Criteria | [Persistence](persistence/README.md) |

A service can call its bus as Python code. Add an [application component](../application_components/README.md)
for repeated behavior across operations, or an [entrypoint](../entrypoints/README.md) when the
service needs to meet a caller or a trigger outside the process.
