"""The records refs name, each read by its own `Get`, on the bus of its bounded context.

    refs = EntityRefs([billing, auth])                        # the contexts it may read
    refs.resolve(EntityRef.parse("billing.Invoice:0192…"))    ->  Invoice(…)
    refs.resolve_many([invoice_ref, member_ref, gone_ref])    ->  [Invoice(…), Member(…), None]

What a payment, a webhook or a job that comes back with a ref uses to read what it points at,
without knowing which bus or which route answers it.

Context: never past the record's own read. Each ref is answered by the `Get` its bounded context
registered for the entity — its interceptors, its answer — and its guards decide anew for whoever
is calling, as for a request from outside: a use case calling a resolution never lends it its own
permission. A record whose entity no bus here reads by a `Get` cannot be resolved.
"""

from collections.abc import Collection, Iterable, Sequence
from typing import Any

from sincpro_framework.bounded_context import BoundedContext
from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.entity import extensions
from sincpro_framework.ddd.entity.entity_ref import EntityRef
from sincpro_framework.ddd.field_access import FieldAccess
from sincpro_framework.ddd.reads.reads import (
    Get,
    GetMany,
    declared_by,
    key_of,
    named_in_type,
)


def _entity_read_as(name: str, entities: Collection[type]) -> type | None:
    """The one of `entities` whose records are read as the class `name` too, by the same key.

        _entity_read_as("MoveDelivery", [Move, Partner])          ->  Move
        _entity_read_as("MoveTracking", [MoveDelivery, Move])     ->  Move
        _entity_read_as("Parcel", [Move, Partner])                ->  None

    Context: the nearest to the core, which has every record its modules extend: a consolidated
    move may have no delivery. `None` too when two entities have a class of that name: either
    could be the one meant.
    """
    extended = [
        one
        for one in entities
        if any(
            kind.__name__ == name and key_of(kind) == key_of(one)
            for kind in extensions.classes_of(one)
        )
    ]
    if len({extensions.root_of(one) for one in extended}) != 1:
        return None
    return min(extended, key=lambda one: len(one.__mro__))


class EntityRefs:
    """Resolves refs over the bounded contexts it is given."""

    def __init__(self, bounded_contexts: Iterable[BoundedContext]) -> None:
        """The bounded contexts whose records it may read, by their name."""
        self.bounded_contexts: dict[str, BoundedContext] = {
            bounded_context.name: bounded_context for bounded_context in bounded_contexts
        }

    def reads(self, ref: EntityRef) -> tuple[BoundedContext, type, type | None]:
        """The bus of `ref`'s bounded context, the `Get` it reads the entity with, and its
        `GetMany` when it registered one — read from what is registered now.

            billing.Invoice:0192…        ->  billing, QueryGetInvoice, QueryGetManyInvoices
            stock.MoveDelivery:0192…     ->  stock, QueryGetMove, None

        1. A bounded context it was not given: `AggregateNotFound`, naming the ones it was.
        2. The entity it reads the ref with: the one the ref names, else the one a module extends
           to make that class (`_entity_read_as`).
        3. None with a `Get`: `AggregateNotFound`, saying what is missing.
        Final: the bus and the reads of that entity.
        """
        bounded_context = self.bounded_contexts.get(ref.bounded_context)
        if bounded_context is None:
            raise exceptions.AggregateNotFound(
                f"{ref}: no bounded context {ref.bounded_context!r} resolves here — "
                f"only {', '.join(sorted(self.bounded_contexts)) or 'none'}"
            )
        gets: dict[type, type] = {}
        many: dict[type, type] = {}
        for dto in bounded_context.dto_registry.values():
            named = named_in_type(dto)
            if named is not None and issubclass(dto, Get):
                gets.setdefault(named[0], dto)
            elif named is not None and issubclass(dto, GetMany):
                many.setdefault(named[0], dto)
        exact = next((one for one in gets if one.__name__ == ref.entity), None)
        entity = exact or _entity_read_as(ref.entity, gets)
        if entity is None:
            raise exceptions.AggregateNotFound(
                f"{ref}: {ref.bounded_context} reads no {ref.entity} by a Get — register one "
                "for its refs to resolve"
            )
        return bounded_context, gets[entity], many.get(entity)

    def resolve(self, ref: EntityRef) -> Any:
        """The record `ref` names, as its `Get` answers it — `AggregateNotFound` when there is
        none, refused as its `Get` refuses whoever is calling."""
        bounded_context, get, _ = self.reads(ref)
        answer: Any = bounded_context(get(id=ref.key))
        return getattr(answer, answer.record_field())

    def read_many(self, refs: Sequence[EntityRef]) -> list[tuple[Any, FieldAccess] | None]:
        """The records `refs` name, in the order asked, each with the field access its own read
        answered it under — what writing it outside its bounded context holds it to; `None` for
        one that is not there.

            read_many([invoice_ref, gone_ref])   ->  [(Invoice(…), <its read's access>), None]

        1. The refs grouped by bounded context and entity, so each entity is read once.
        2. Each group under the guards of its own reads, decided anew: its `GetMany` when the
           context registered one, else its `Get` ref by ref.
        Final: one record and its access, or `None`, per ref asked; a refusal is raised, as any
        call raises it.
        """
        found: dict[EntityRef, tuple[Any, FieldAccess] | None] = {}
        grouped: dict[tuple[str, str], list[EntityRef]] = {}
        for ref in refs:
            grouped.setdefault((ref.bounded_context, ref.entity), []).append(ref)
        for group in grouped.values():
            bounded_context, get, many = self.reads(group[0])
            if many is not None:
                answer: Any = bounded_context(
                    many(ids=list(dict.fromkeys(one.key for one in group)))
                )
                entity, _ = declared_by(get)
                key = key_of(entity)
                held = {
                    str(getattr(one, key)): (one, answer.field_access)
                    for one in getattr(answer, answer.records_field())
                }
                found.update({one: held.get(one.key) for one in group})
                continue
            for one in group:
                try:
                    answered: Any = bounded_context(get(id=one.key))
                except exceptions.AggregateNotFound:
                    found[one] = None
                    continue
                found[one] = (
                    getattr(answered, answered.record_field()),
                    answered.field_access,
                )
        return [found.get(one) for one in refs]

    def resolve_many(self, refs: Sequence[EntityRef]) -> list[Any]:
        """The records `refs` name, in the order asked — `None` for one that is not there
        (`read_many`, without the access each was read under).

            resolve_many([invoice_ref, member_ref, gone_ref])   ->  [Invoice(…), Member(…), None]
        """
        return [None if one is None else one[0] for one in self.read_many(refs)]
