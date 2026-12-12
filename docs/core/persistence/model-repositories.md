# Model repository access

A model can look up records or save an instance through the common repository of its bounded
context. Declare `RepositoryReadable` for class lookups or `ActiveRecordMixin` for class lookups
and instance saves. Model construction, mapping and repository injection use the existing paths.

## Define the model

```python
from dataclasses import dataclass
from typing import Self

from sincpro_framework.ddd import Entity, ActiveRecordMixin
from sincpro_framework.ddd.exceptions import AggregateNotFound


@dataclass
class Reservation(ActiveRecordMixin, Entity):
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
bus.configure_model_repository(Reservation)
```

Pass the bounded context's model classes or a context-specific mixin in this one setup call.
For example, declare `class ReservationsModel(ActiveRecordMixin): ...`, pass
`ReservationsModel` to `configure_model_repository()`, and inherit it from each writable model
owned by that context. Use `RepositoryReadable` for a context mixin that exposes only the
class methods. A SQL context can also pass the classes from its mapper registry after mapping.
Each provisioned class exposes the generic repository through its
`repository` class attribute for the duration of a Feature or ApplicationService execution.
The getter resolves it when called. A bus lookup such as `Reservation.get(identity)`
behaves like the same lookup through `self.repository`. Use the existing
`self.repository.context()` for work that needs a shared transaction or lazy relationships.
The SQL and memory adapters bind their unit for the duration of that block.

To put this setup alongside the context's persistence, define the context-specific mixin
in `infrastructure/orm_active_record.py`. Its base comes from the framework's domain API.
Keep project imports out of that module so it can be loaded independently of the bus, mappings
and dependency configuration. In `infrastructure/dependencies.py`, register the common
repository and pass the context-specific mixin to `configure_model_repository()`.
Projects that enforce layer imports can allow their domain models to import this single module
of their own context.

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
`Model.repository` returns the common repository itself. Use it for operations outside the
model's convenience methods. For example, `Reservation.group_by(["confirmed"])` and
`Reservation.measures(total=("count", "id"))` use the same aggregation implementation as
the corresponding repository calls. Stores opt in to analytics through `Analyzes`. A store
without that capability raises a configuration error on a model analytics call.

For a custom repository adapter,
`model_repository_scope(repository)` in `sincpro_framework.common.units.model_repository`
binds the same repository contract around the adapter's operation. The adapter defines its own
authorization and transaction guarantees.

## Contract

| API | Behavior |
|---|---|
| `Model.get(id, detail=...)` | Returns the aggregate or `None`. Forwards detail and locking options to the common repository. |
| `Model.browse(ids)` | Reads existing visible records in the requested order. Check completeness when the rule requires every identity. |
| `Model.search(criteria)` | Returns one `EntityCollection` page with its metadata. Use `Model.fetch_all(criteria)` when the whole result is known to be small. |
| `Model.count(criteria)` | Counts the matching records with the repository's usual count metadata. |
| `Model.measures(...)`, `Model.distinct(...)` | Compute named measures or distinct field values in the store. |
| `Model.group_by(...)`, `Model.group_by_levels(...)`, `Model.count_groups(...)` | Return flat groups, grouped buckets with measures and drill-down criteria, or the number of first-level groups. |
| `Model.repository` | Returns the repository injected into the bus, or the active unit bound to the operation. It includes all the methods the adapter offers. |
| `instance.save()` | Delegates to the same `save` as the Feature. Use a unit of work to commit multiple writes together. |

Open the unit on the repository authorized for the operation. In SQL, model queries and lazy
relationships use the same policy and identity map. A change of access policy needs its own
unit. A nested handler using the same common repository keeps the authorized unit. A handler
of another bus uses its own repository and restores the outer binding when it returns.
An asyncio task or thread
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
