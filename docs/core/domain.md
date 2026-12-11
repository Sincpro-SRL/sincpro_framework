# Domain model

The domain owns the rules that remain true regardless of how an operation is invoked. In
billing, currency compatibility, allowed invoice states and valid reversals belong to the
model. The Feature decides which records to load and how to coordinate the work. The
repository commits the result. A gateway serializes it.

<a id="entity-and-aggregate"></a>

## Entities, aggregates and values

An entity has identity and can change over its lifetime. Framework entities carry an ID,
timestamps and a version. An aggregate groups the state it must keep consistent through one
business operation. Relation annotations and database foreign keys describe structure.
Aggregate ownership and the transaction determine which changes must succeed together.

A value object expresses a value and its rules. Currency, language and tenant-dependent
values require explicit representation when they affect semantics. [Money](money.md) provides
currency-aware amounts and rounding. [Tenant-scoped values](by-tenant.md) represent values that
vary with tenant context. A tenant-scoped value is a type of data, while the
[tenancy component](../application_components/identity/tenancy.md) controls execution and data access.

## Facts and state

A domain event describes a fact that already occurred. Recording a domain event on an entity
can support audit and downstream work while the entity's current state remains in mapped
tables. A model using event sourcing instead reconstructs its current state from a stream of
facts. Select the write and read model deliberately for each aggregate. See
[events and delivery](../application_components/events.md).

<a id="metamodel"></a>

## Metamodel and published vocabulary

The runtime metamodel combines model declarations and the facts available from the repository
adapter. It describes identity, properties, relations and query capabilities. A gateway can
publish schemas and operation metadata so that clients use the same vocabulary. Presentation
decisions remain with the consumer. Server-side checks, permissions and transactional rules
still apply even when a client can validate a subset locally.

Use the [contract export specification](../entrypoints/contracts.md) to follow a model
across the boundary. For the underlying implementation and parity checks, see
[metamodel source](../../sincpro_framework/ddd/metamodel/) and
[metamodel tests](../../tests/ddd/metamodel/).
