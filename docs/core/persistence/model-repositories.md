# Active Record support

An aggregate can own a rule and, when selection is part of that rule, look up records in the
repository of its bounded context. Model access is optional and delegates to the existing
repository, Data Mapper and Unit of Work.

## Read and save through a model

```python
from dataclasses import dataclass
from typing import Self

from sincpro_framework.ddd import Entity, ModelRepositories, RepositoryWritable
from sincpro_framework.ddd.exceptions import AggregateNotFound


@dataclass
class Reservation(RepositoryWritable, Entity):
    confirmed: bool = False

    def confirm(self) -> None:
        self.confirmed = True

    @classmethod
    def confirm_by_id(cls, identity: str) -> Self:
        reservation = cls.get(identity)
        if reservation is None:
            raise AggregateNotFound(f"Reservation {identity} was not found")
        reservation.confirm()
        return reservation


# At bounded-context construction.
models = ModelRepositories().register(Reservation)

# In a use case, using the repository authorized for the request.
with repository.context() as unit, models.activate(unit):
    reservation = Reservation.confirm_by_id(identity)
    reservation.save()
```

| API | Behavior |
|---|---|
| `Model.get(id, detail=...)` | Returns the aggregate or `None`. Supports the same detail and locking options as the underlying reader. |
| `Model.browse(ids)` | Reads existing visible records in the order requested. Check completeness when the rule requires every identity. |
| `Model.search(criteria)` | Returns one `EntityCollection` page and its metadata. Use an explicit full read or batching when the rule needs every match. |
| `Model.repository` | Returns the repository composed for the model in this operation. Use it for named queries and other repository methods. |
| `instance.save()` | With `RepositoryWritable`, delegates to the active repository. Use a business method to change the instance first. SQL and memory follow their existing save, hook, version and transaction contracts. |

`RepositoryReadable` adds the lookup methods and exposes the `ModelReader` contract.
`RepositoryWritable` adds `save()` and defaults to the full `AggregateRepository` interface.
Either mixin can take the repository type as its type argument for typed access to named methods.
Entity construction and a rule such as `reservation.confirm()` work with an ordinary in-memory
instance.

## Compose a named repository

```python
from dependency_injector import containers, providers

from sincpro_framework.ddd import (
    AggregateRepository, Condition, Criteria, EntityCollection, ModelRepositories,
)


class Reservations(AggregateRepository[Reservation]):
    def pending(self) -> EntityCollection[Reservation]:
        return self.search(Criteria(selection=Condition(field="confirmed", value=False)))


class Container(containers.DeclarativeContainer):
    store = providers.Dependency()
    reservations = providers.Factory(Reservations, repository=store)


container = Container(store=repository)
models = ModelRepositories().register(Reservation, container.reservations)

with repository.context() as unit, models.activate(unit):
    pending = Reservation.repository.pending()
```

For static typing in this example, declare `Reservation(RepositoryWritable["Reservations"], Entity)`.
The scope resolves the factory once per model on first access. It rebinds any
`AggregateRepository` the factory returns to the exact unit supplied by the use case, preserving
its concrete type and named methods. Associate each model class once per bounded context. Install
the registry through the application's composition root, for example as a Feature dependency.
A concrete repository that implements domain queries through `Criteria` and `IRepository` can
live in the domain. Implement SQL statements, HTTP calls and external mappings in adapters.

A standalone adapter that implements the per-model `ModelReader[Model]` contract can be used with
`models.activate()` and its own authorization. It can map HTTP responses into local aggregates
and may expose additional typed domain operations. It must honor the Criteria and locking
options it accepts or raise a clear error. An absent record and a transport failure are distinct
results. A remote write follows the guarantees of its remote service.

## Scope, relationships and events

- Activate SQL and memory model repositories inside the authorized `repository.context()`.
  Use a narrowed SQL repository to open the unit itself, so lazy relations and model queries
  share the same access policy. A different access policy needs its own unit and identity map.
- Keep a borrowed `Model.repository` and deferred relations within that operation. Moving work
  to another thread or asyncio task requires a new scope and unit there. A nested model scope
  replaces the bindings for its duration and restores the outer scope on exit.
- Choose detail or prefetch when returning aggregates with data that callers need outside the
  operation. A lazy traversal over many roots can issue a query per root. A detail page can
  contain only part of a collection. For an invariant over the whole collection, explicitly
  obtain the whole relation within the unit.
- Inside one bounded context, a model can name another aggregate it needs for its rule. Coordinate
  changes to multiple roots in a domain operation with an explicit consistency requirement and a
  unit owned by the caller. When another bounded context owns the data or effect, use its service
  contract through a domain port if the rule requires it.
- Read execution metadata through `use_context()`. Express business inputs such as the valuation
  date in the method or policy. Record business events with `Entity.record()`. Keep bus dispatch,
  subscribers and application responses at the application boundary. Configured
  `PublishOnCommit` uses the same path for `instance.save()` and repository saves.

See [transactions](transactions.md), [access policy](access.md) and the
[design and pilot](plan-acceso-desde-el-dominio.md).
