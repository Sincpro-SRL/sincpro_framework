# Design a service with Sincpro Framework

Suppose Billing accepts a request to post an invoice and Collections reacts to the posting.
Three independent design choices determine what happens: who owns the business rule, where
the work executes and which writes can commit together.

## Place the rule before choosing the transport

Hexagonal architecture gives the application a boundary. A **port** expresses an operation
in the vocabulary its caller needs. An **adapter** translates between that operation and a
particular protocol, provider or storage engine. An inbound adapter might turn HTTP into a
command. An outbound adapter might turn a request for an exchange rate into a vendor API
call and translate the answer into the currency and amount Billing understands.

| Responsibility | Example | Sincpro implementation |
|---|---|---|
| Domain | An invoice can only be posted from an allowed state. | An entity method checks the transition. The aggregate groups the parts that must remain consistent. A domain event records the fact that posting occurred. |
| Application service layer | Load the invoice, check access, invoke posting and save. | A Feature answers one use case. An ApplicationService coordinates Features. An Interaction supports a client-driven workflow spanning calls. |
| Outbound adapter | Translate partner rate formats and failures into the application's vocabulary. | Register the adapter as a dependency. A protocol can express the interface the Feature and its test double share. |
| Infrastructure and composition | Supply a database, map tables, configure transport and wire dependencies. | The composition root chooses providers. Database constraints may enforce an invariant across writers; the domain gives that invariant its business meaning. |

A useful placement test is to replace HTTP with a queue, then replace the external provider
with a fake. The invoice transition should still have the same meaning. A Feature is atomic
in the sense of **one application intent**. Its decorator does not open a transaction.
The [repository unit of work](persistence/transactions.md#join-and-commit) supplies that guarantee.

## Registration, runtime and built-in operations

In the [runnable catalog service](../entrypoints/first-service.md), the DTO names the request,
the Feature implements it and the bus decorator registers their association. The REST
decorator describes a binding. At runtime the bus dispatches the DTO; the gateway handles
the wire. The programming model combines declarative registration with ordinary Python
classes and methods. Domain rules can be exercised directly and the complete use case
can be exercised through its bus.

For standard reads, compose typed DTOs with `EntityReads[T]` for supported operations
such as lookup and search. For writes, `EntityEdits[T]` and `EntityImports[T]` supply
reusable edit and import flows. The host selects the operations and enforces access and
business rules. Posting an invoice with accounting consequences deserves a named command.
[Record operations](../application_components/records.md)

## Place contexts, processes and data independently

A modular monolith runs several bounded contexts as one deployed application. A microservice
deployment moves an owner behind a process and network boundary. Either design still
needs explicit data ownership. Here A through E denote different business contexts.

| Data placement | Why choose it | Consequence for a use case |
|---|---|---|
| A through E share one database | Operate one store and coordinate related local writes. | Repositories using the same Sincpro Database object may join the same active unit. A shared server address alone establishes no shared transaction. |
| Each context owns a database | Deploy, migrate or recover each owner's data independently. | A's commit cannot roll back B's commit. Define how a caller recovers partial progress. |
| A, B and C share one database; D and E share another | Keep selected local invariants together while separating other workloads. | A and B can join a compatible local unit. A change spanning C and D crosses a commit boundary even when both run in one process. |

Use the [remote bus](../entrypoints/remote-contexts.md) when a caller needs an answer from a
remotely hosted operation. Use [event-driven delivery](../application_components/events.md)
when consumers react to a fact on their own schedule. A remote call can lose its response
after commit. A published fact can arrive twice. Design the retry at the boundary where
the business effect occurs.

## Choose the storage model

An ORM maps domain objects and relations to relational tables. In the SQLAlchemy adapter,
`template_table.entity_table` constructs a table definition with framework conventions,
and `map_aggregates` associates types and tables. The deployment applies schema changes
through migrations. A **mixin** adds an opt-in capability to a Python type. For example,
`AuditedMixin` supplies actor fields, while the mapping needs audit columns and the
database configuration supplies the actor. `ArchivableMixin` supports retiring a record
while keeping it available by identity. [Mapping walkthrough](persistence/guide.md) ·
[Entity mixins](../../sincpro_framework/ddd/entity/mixins/)

Storage models answer different questions. A relational database can enforce constraints
and commit related rows. A key–value store can hold scoped working state with an expiry.
Object storage holds bytes addressed by an object key. An event stream represents ordered
facts and can itself be persisted in a relational table. Choose the model based on the
reads, writes and failure behavior the use case needs. [Context stores](context.md#store-selection) ·
[Object storage](../application_components/object-storage.md)

## Storing events, rebuilding state and publishing messages

A row-backed invoice can record domain events while its current fields remain the source
for the next read. With `EventSourcedMixin`, the stream is authoritative: the repository
rebuilds the entity by applying its events in order and saves changes by appending new
events. Two writers starting from the same version compete for the next stream version.
The losing writer must reload before making another decision. Publishing selected events to
another service is a separate responsibility under either storage model.
[Event-sourced implementation](../../sincpro_framework/ddd/entity/mixins/event_sourced.py) ·
[Publication and recovery](../application_components/events.md#record-and-publish)
