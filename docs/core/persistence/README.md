# Persistence

Persistence translates domain state into storage operations and answers typed questions about
that state. Entities describe business data. Repositories provide the read and write contract.
A mapping describes how an adapter persists an entity. Use cases determine when those
operations form one unit of work.

| Area | Contract |
|---|---|
| Model and mapping | [Entities, relations and repository usage](guide.md) |
| Model repository access | [Opt-in Active Record support](model-repositories.md) |
| Read contract | [Criteria](criteria.md) and [row and field policy](access.md) |
| Write contract | [Transactions and contention](transactions.md), [hooks](hooks.md), [repository rules](rules.md) |
| Extensibility | [External entity extensions](extensions.md) and [a working extension](extension-example.md) |
| Production change | [Migrations](migrations.md), [event publication](../../application_components/events.md) |

## The patterns, and why these

Persistence follows three patterns from Fowler's
[Patterns of Enterprise Application Architecture](https://martinfowler.com/eaaCatalog/):

| Pattern | In the framework | Why |
|---|---|---|
| [Repository](https://martinfowler.com/eaaCatalog/repository.html) | `IRepository`, `MemoryRepository`, the SQLAlchemy `Repository` | A Feature asks for aggregates by `Criteria`; it never writes SQL, and the same Feature runs on memory in tests |
| [Data Mapper](https://martinfowler.com/eaaCatalog/dataMapper.html) | `map_aggregates(registry, {Invoice: invoice_table})` | Entities stay plain dataclasses with no database import; mapping lives beside the tables |
| [Unit of Work](https://martinfowler.com/eaaCatalog/unitOfWork.html) | `with repository.context():` | One commit per business operation; nested use cases on the same database join it |

The framework offers [Active Record support](model-repositories.md) as an optional entry point
to its repositories. A model can look up records by class or save an instance inside a composed
operation. The same Data Mapper and Unit of Work handle persistence, and rules over loaded state
can be tested with ordinary dataclasses.

Memory repositories are useful for rules and selected persistence tests. Validate SQL
translation, version conflicts, constraints and lock behavior against the deployed database
engine. A test against a memory adapter cannot establish a SQL execution plan or guarantee
that a particular isolation level protects a concurrent business invariant.

## Select a topology

- **One database, several bounded contexts.** Retain context ownership of tables. Use a
  shared unit where an invariant needs records across modules and the contexts use the same
  database unit. Compose migrations in dependency order.
- **One database per context.** Each context owns its commits. Cross-context effects need a
  delivery and reconciliation contract. A local bus call can still cross a database boundary.
- **Event-sourced aggregate.** The append operation owns the ordered stream and its version.
  Reads use reconstruction or a projection. Select this where that model serves an actual
  requirement and define event compatibility and projection recovery.

When moving a module out of a process, first identify what used to be atomic. Remote
execution changes latency and failure semantics. It does not preserve a transaction across
services. See [remote contexts](../../entrypoints/remote-contexts.md).
