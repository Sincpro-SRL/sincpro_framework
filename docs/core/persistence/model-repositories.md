# Model repository access

A model can look up records or save an instance through the common repository of its bounded
context. Declare `RepositoryReadable` for class lookups or `ActiveRecordMixin` for class lookups
and instance saves. Model construction, mapping and repository injection use the existing paths.

## Define the mixin and connect its repository

Define the context's mixin in `infrastructure/orm_active_record.py`. This module imports
the framework's mixin and can be loaded independently of the bus, mappings and dependency
configuration.

```python
# reservations/infrastructure/orm_active_record.py
from sincpro_framework.ddd import ActiveRecordMixin as FrameworkActiveRecordMixin


class ActiveRecordMixin(FrameworkActiveRecordMixin):
    """Use the repository configured by the reservations context."""
```

In `dependencies.py`, register the common repository and provision the mixin once.
The framework uses inheritance to recognize the models that belong to this binding.

```python
# reservations/infrastructure/dependencies.py
from .orm_active_record import ActiveRecordMixin


def register_dependencies(bus, repository):
    bus.add_dependency("repository", repository)
    bus.configure_model_repository(ActiveRecordMixin)
```

Projects that enforce layer imports can allow their domain models to import this single
module of their own context.

## Define and map a model

```python
# reservations/domain/reservation.py
from dataclasses import dataclass
from typing import Self

from sincpro_framework.ddd import Entity
from sincpro_framework.ddd.exceptions import AggregateNotFound

from reservations.infrastructure.orm_active_record import ActiveRecordMixin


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

In SQLAlchemy, the existing `tables.py` maps concrete entities to their tables. For example,
it calls `map_aggregates(mapper_registry, {Reservation: reservation_table})`. The mapping
gives the SQL adapter the table for `Reservation`. Provisioning gives subclasses of the
mixin their common repository during execution. Domain rules such as `confirm()` also
run on an ordinary in-memory instance.

## Call the model

```python
class ConfirmReservation(Feature):
    def execute(self, command: ConfirmReservationCommand) -> ConfirmReservationResponse:
        reservation = Reservation.confirm_by_id(command.reservation_id)
        reservation.save()
        return ConfirmReservationResponse(reservation_id=reservation.id)
```

The bus resolves the model's repository during the Feature call. If the use case needs
multiple writes to commit together or needs lazy SQL relationships, it can open a unit of
work with the authorized repository. The model then uses that unit.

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
