# Model repository access

A model can look up records or save an instance through the common repository of its bounded
context. Declare `RepositoryReadable` for class lookups or `RepositoryWritable` for class lookups
and instance saves. Model construction, mapping and repository injection use the existing paths.

## Define the model

```python
from dataclasses import dataclass
from typing import Self

from sincpro_framework.ddd import Entity, RepositoryWritable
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
```

Both entry points use the same rule. Use `confirm()` directly when the caller already has the
reservation, for example after a batched read or while testing the rule in memory.

## Inject the common repository

At composition time, inject the bounded context's existing repository under the
`repository` dependency. A project using Dependency Injector can pass the repository its
container already builds.

```python
bus.add_dependency("repository", container.repository())
```

A Feature uses the same `self.repository` dependency and transaction it already uses. The
SQL and memory repositories make themselves available to opted-in models for the duration of
`context()`. Each entity opts in through its mixin.

```python
from sincpro_framework.ddd import Transacts


class ConfirmReservation(Feature):
    repository: Transacts

    def execute(self, command: ConfirmReservationCommand) -> ConfirmReservationResponse:
        with self.repository.context():
            reservation = Reservation.confirm_by_id(command.reservation_id)
            reservation.save()
        return ConfirmReservationResponse(reservation_id=reservation.id)
```

Use the concrete repository type when the Feature also needs its adapter-specific options.
`Model.repository` returns an
`AggregateRepository[Model]` bound to the common unit. For a custom repository adapter,
`model_repository_scope(repository)` in `sincpro_framework.ddd.repositories.model_access`
binds the same repository contract around the adapter's operation. The adapter defines its own
authorization and transaction guarantees.

## Contract

| API | Behavior |
|---|---|
| `Model.get(id, detail=...)` | Returns the aggregate or `None`. Forwards detail and locking options to the common repository. |
| `Model.browse(ids)` | Reads existing visible records in the requested order. Check completeness when the rule requires every identity. |
| `Model.search(criteria)` | Returns one `EntityCollection` page with its metadata. Use `Model.repository.fetch_all()` or `stream()` when the rule needs every match. |
| `Model.repository` | Provides every model-scoped method on `AggregateRepository`, including `count()`, `exists()` and `get_by()`. Access requires an active repository context. |
| `instance.save()` | Delegates to the active repository. SQL and memory use their existing hooks, version checks and transaction rules. |

Open the unit on the repository authorized for the operation. In SQL, model queries and lazy
relationships use the same policy and identity map. A change of access policy needs its own
unit. Nested operations restore the outer repository when they exit. An asyncio task or thread
opens a unit of its own. Keep a borrowed repository view and any deferred relationships
inside the operation.

A model can use another aggregate of the same bounded context when its rule needs it.
Changes across multiple roots need a unit that can enforce their consistency requirement.
When another bounded context owns the data or effect, call its service through an explicit
contract. Use `use_context()` for execution metadata and pass inputs such as the valuation
date in the method or policy. Record business events with `Entity.record()`. The application
owns bus dispatch, subscribers and response DTOs. Configured `PublishOnCommit` follows the same
path for instance and repository saves.

Use `AggregateRepository[T]` for named queries that are shared across multiple rules. A
concrete repository expressed through `Criteria` and `IRepository` can live in the domain.
SQL statements, HTTP calls and external mappings belong in their adapters.

## Adoption criteria

Use model-level access when selecting the records is part of a business rule that callers
would otherwise repeat. Keep the core rule callable on records that are already loaded.
Measure query count for operations that traverse multiple roots and verify that the rule
receives complete collections. A relation included in a detail request may contain just
one page.

The ledger pilot compares `Entry.post_by_id()` using lazy relationships with batched
prefetch followed by `Entry.post()`. Both produce the same posting events. For two
entries, with more than 40 lines on one of them, the test observes four SQL queries with
lazy loading and two with prefetch.

See [repository access policies](access.md) and [transactions](transactions.md).
