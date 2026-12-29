"""The model of an entity and its description, for a project and for the framework's own readers.

model_of(Sale).computations
model_of(Sale).affects["customer"]
description_of(Sale)                                   as memory holds it
description_of(Sale, StoreFacts(identity="id", …))     as a store that knows more holds it
contract_of(Sale)                                      what a client is published
register_facts_source(<a store>)                       … with what that store knows of its classes
"""

import copy
import dataclasses
from typing import Any

from sincpro_framework.ddd.entity import extensions
from sincpro_framework.ddd.entity.entity import Entity
from sincpro_framework.ddd.entity.entity_collection import identity_name
from sincpro_framework.ddd.entity.entity_meta import Meta, related_class
from sincpro_framework.ddd.metamodel.domain.facts import StoreFacts
from sincpro_framework.ddd.metamodel.domain.model import Model
from sincpro_framework.ddd.metamodel.infrastructure.registry import FactsSource, models
from sincpro_framework.ddd.metamodel.services.contract import rendered
from sincpro_framework.ddd.metamodel.services.description import (
    described,
    extended_fields,
    held_relations,
)


def model_of(declared: type) -> Model:
    """The compiled model of `declared` — compiled the first time, the same object after."""
    return models.of(declared)


def forget_models(*declared: type) -> None:
    """The models of `declared` — every model, when none is named — compiled again when next read:
    what a mapping or an extension calls once it changed what a class declares.

        forget_models(Sale)    a relation was installed on Sale
        forget_models()        an extension overlaid fields of several entities
    """
    models.forget(*declared)


def description_of(declared: type, facts: StoreFacts | None = None) -> Meta:
    """The description of `declared` as a store with these `facts` holds it — with none, as the
    annotations say it and with no identity: a value object, or a check a store did not ask for.

        description_of(Size)                                      ->  Meta(identity="", …)
        description_of(Sale, StoreFacts(identity="id"))           ->  Meta(identity="id", …)

    What is described here is what one reader checks a criteria against; it changes nothing of
    what is published (`contract_of`), which asks the store that keeps the entity
    (`register_facts_source`).
    """
    return described(
        models.of(declared), facts if facts is not None else StoreFacts(identity="")
    )


def register_facts_source(source: FactsSource) -> None:
    """Teaches the published contract to ask another store what it knows of the classes it keeps:
    the field a record is found by, what may be empty, which relation a filter crosses.

        register_facts_source(
            lambda entity: StoreFacts(identity="code") if entity in ledgers else None
        )
        contract_of(Account)["x-sincpro"]["identity"]    ->  "code"

    The source receives a class and answers its `StoreFacts`, or `None` when it does not keep it;
    the last one registered is asked first. The classes SQLAlchemy maps are asked this way of the
    framework's own data layer.
    """
    models.add_source(source)


def _as_annotated(declared: type) -> StoreFacts:
    """What the annotations of `declared` alone say, what extends it aside: found by its first
    field, a field holding another entity a relation no filter crosses."""
    return StoreFacts(
        identity=identity_name(declared),
        relations=held_relations(models.of(declared), False),
    )


def _kept_by_no_store(declared: type) -> StoreFacts:
    """What is published of an entity no store keeps: what its annotations say (`_as_annotated`)
    and the fields its extensions add (`extensions.under`), each extension described once."""
    added = (
        (description_of(one.entity, _as_annotated(one.entity)), one.fields)
        for one in extensions.under(declared)
    )
    return dataclasses.replace(
        _as_annotated(declared),
        extended=extended_fields(added, models.of(declared).annotations),
    )


def _held_entities(declared: type) -> list[type]:
    """The entities a published field of `declared` holds — one, or a list of them —, whether the
    field is its own or one its extensions add: each one a definition its contract points at.

        Move(customer: Customer | None), extended by MoveDelivery(carrier: Carrier | None)
            ->  [Customer, Carrier]
    """
    annotations = list(models.of(declared).annotations.values())
    for extension in extensions.under(declared):
        added = models.of(extension.entity).annotations
        annotations += [added[name] for name in extension.fields if name in added]
    held = (related_class(annotation)[0] for annotation in annotations)
    return [one for one in held if one is not None and issubclass(one, Entity)]


_contracts: dict[type, tuple[int, dict[str, Any]]] = {}
"""Each contract `contract_of` rendered, with the models' revision it was rendered at."""


def contract_of(declared: type) -> dict[str, Any]:
    """The published contract of `declared`: its JSON Schema 2020-12 with one `x-sincpro` per
    schema and per property, and the entities its relations point at under `$defs`.

        contract_of(Sale)
            ->  {"type": "object", "title": "Sale", "properties": {…},
                 "x-sincpro": {"entity": "Sale", "identity": "id", "version": "3f9c…", …},
                 "$defs": {"Customer": {…}, "SaleLine": {…}, "Discount": {…}}}

    1. The entities reached: `declared`, then each entity a field of one reached holds
       (`_held_entities`), once each.
    2. Each described as the store that keeps it knows it, asked now (`models.facts_of`) — or,
       when none does, as its annotations say (`_kept_by_no_store`) —, and rendered with the
       fingerprint of its model as its version; each shape a record holds inside written once, by
       its class's name (`shapes`), the entities' names taken from the start.
    3. Held with the models' revision: rendered again only once a model was let go or another
       store is asked (`models.revision`) — a gateway asks for the same contract from every
       route, catalog and document it builds.
    Final: a copy of the schema of `declared` — the caller may write on it —; the entities and
    the shapes beside it under `$defs`.
    """
    revision = models.revision
    held = _contracts.get(declared)
    if held is not None and held[0] == revision:
        return copy.deepcopy(held[1])
    reached: list[type] = [declared]
    for one in reached:
        for held_entity in _held_entities(one):
            if held_entity not in reached:
                reached.append(held_entity)
    shapes: dict[str, Any] = {one.__name__: {} for one in reached}
    schemas = {
        one.__name__: rendered(
            described(models.of(one), models.facts_of(one) or _kept_by_no_store(one)),
            models.of(one).fingerprint,
            shapes,
        )
        for one in reached
    }
    contract = schemas.pop(declared.__name__)
    beside = {**shapes, **schemas}
    beside.pop(declared.__name__)
    if beside:
        contract["$defs"] = beside
    _contracts[declared] = (revision, contract)
    return copy.deepcopy(contract)
