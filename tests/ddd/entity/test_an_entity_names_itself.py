"""`Self` in an annotation is the entity it is written in: a folder inside of another, a document and
the one it corrects.

    parent: Self | None            ->  one record of the same entity
    inside: list[Self]             ->  several of them
    the core's `origin: Self`, on the class a module extends it with    ->  the core's entity
"""

from dataclasses import dataclass, field
from typing import Self

from sincpro_framework.ddd import Entity, EntityCollection, EntityID
from sincpro_framework.ddd.entity import extensions
from sincpro_framework.ddd.entity.entity_id import key_of
from sincpro_framework.ddd.entity.entity_meta import annotations_of, related_class


@dataclass
class InATree:
    """What any entity that hangs from another one has; it is no entity by itself."""

    parent_id: EntityID[Self] | None = None
    parent: Self | None = None


@dataclass
class Folder(InATree, Entity):
    name: str = ""
    inside: list[Self] = field(default_factory=list)
    linked: EntityCollection[Self] = field(default_factory=EntityCollection)


@dataclass
class Move(InATree, Entity):
    origin: Self | None = None


@dataclass
class MoveDelivery(Move):
    route: str = ""
    follows: Self | None = None


extensions.register(Move, MoveDelivery, ("route", "follows"))


def test_it_is_the_entity_that_has_the_field_and_not_the_class_it_took_it_from():
    declared = annotations_of(Folder)

    assert related_class(declared["parent"]) == (Folder, False)
    assert related_class(declared["inside"]) == (Folder, True)
    assert related_class(declared["linked"]) == (Folder, True)
    key = key_of(declared["parent_id"])
    assert key is not None and key.entity is Folder


def test_a_field_of_the_core_names_the_core_in_the_class_of_a_module():
    declared = annotations_of(MoveDelivery)

    assert related_class(declared["origin"]) == (Move, False)
    assert related_class(declared["parent"]) == (Move, False)
    assert related_class(declared["follows"]) == (MoveDelivery, False)
