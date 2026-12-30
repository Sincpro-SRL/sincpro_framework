"""What extends an entity: which classes add fields to it, and who owns each field.

    Move ← MoveDelivery(route) ← MoveTracking(carrier)       a chain of modules
    Move ← MoveFiscal(cufd)                                  a sibling

The data layer registers an extension when it maps it (`map_aggregates`); everything that has to
know whose a field is asks here — `Meta` (the owner of each field), the answer's schema and its
shape (flat, or each extension under its own key), `Edit` (which class a record is created as),
and the filters (which table a field lives in). So does whoever looks a record up by the name of
its class, which a module changes when it extends the record: its history, the events that go out,
a reference to it. Nothing here knows how the fields are stored.
"""

import re
from dataclasses import dataclass
from typing import Any

from sincpro_framework.ddd import exceptions


def identity_of(entity: type) -> str:
    """How a class is named wherever a row says what it is: its module and its qualified name.

    The mapper's `polymorphic_identity`, the literal a statement compares and the value a core
    stores in its `extension_type` column must be the same text, so the rule is written once. Two
    modules that both define a `MoveDelivery` are two identities.
    """
    return f"{entity.__module__}.{entity.__qualname__}"


@dataclass(frozen=True)
class EntityExtension:
    """One registered extension of an entity: the class that adds fields, the root it adds
    them to, and what everything else needs to know about it without reading the class again.

        register(Move, MoveDelivery, ("route",))
        ->  EntityExtension(entity=MoveDelivery, root=Move, fields=("route",),
                            key="delivery", identity="billing.domain.MoveDelivery", depth=…)
    """

    entity: type
    """The class that adds the fields."""
    root: type
    """The entity at the top of its chain: the one whose reads answer it."""
    fields: tuple[str, ...]
    """The fields it adds: those of its own, not the ones it inherits."""
    key: str
    """Where a delegated answer nests it: `MoveDelivery` under `Move` is `delivery`."""
    identity: str
    """What a row of this class is called (`identity_of`)."""
    depth: int
    """How far down its chain it stands; the deepest is asked first."""


EXTENSIONS: dict[type, list[EntityExtension]] = {}
"""By root, in the order they were registered."""

BELOW: dict[type, list[EntityExtension]] = {}
"""By every class an extension extends — its root, another module's —, in the order they were
registered: what `under` answers, asked of each entity on every read and event."""

MADE_OF: dict[type, tuple[type, ...]] = {}
"""By consolidated class, the entity and the extensions it is made of."""

OVERLAYABLE = ("label", "help", "readonly", "required")
"""What a module may say differently about a field of the core: how it is shown, never what it is."""

OVERLAYS: dict[type, dict[str, dict[str, Any]]] = {}
"""By entity, field by field, what modules changed about how a field is shown."""

DELEGATED: set[type] = set()
"""Roots whose answers nest each extension under its key, instead of writing its fields flat."""


def key_of(root: type, entity: type) -> str:
    """`MoveDelivery` under `Move` → `delivery`; a name that does not start with the root's is
    written whole, in snake case."""
    name = entity.__name__
    if name.startswith(root.__name__) and name != root.__name__:
        name = name[len(root.__name__) :]
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def register(root: type, entity: type, fields: tuple[str, ...]) -> EntityExtension:
    """Records `entity` as an extension of `root` adding `fields` — what `map_aggregates`
    calls for each extension it maps.

    Context: registering the same class again replaces it rather than doubling it, so a module
    mapped twice (a test, a reload) stays one extension.

        register(Move, MoveDelivery, ("route",))
            ->  EntityExtension(entity=MoveDelivery, root=Move, fields=("route",),
                                key="delivery", identity="billing.domain.MoveDelivery", …)
        register(Move, MoveDelivery, ("route", "carrier"))   # again: replaces the first
        register(Move, OtherDelivery, ...)    # key "other_delivery" — no clash, appended
        # a class elsewhere also named MoveDelivery  ->  raises ProgrammingError(
        #     "... would both be `delivery` in a delegated answer of Move: rename one ...")

    1. The extension described: its key under the root, its identity, its depth (`__mro__`).
    2. Any earlier registration of the same class under this root is dropped.
    3. Another extension already answering under the same key is refused — a delegated answer
       would nest both under one name.
    Final: appended in registration order, under its root and under every class it extends
    (`BELOW`), and handed back.
    """
    found = EntityExtension(
        entity, root, fields, key_of(root, entity), identity_of(entity), len(entity.__mro__)
    )
    registered = EXTENSIONS.setdefault(root, [])
    registered[:] = [one for one in registered if one.entity is not entity]
    clash = next((one for one in registered if one.key == found.key), None)
    if clash is not None:
        raise exceptions.ProgrammingError(
            f"{entity.__module__}.{entity.__name__} and {clash.entity.__module__}."
            f"{clash.entity.__name__} would both be `{found.key}` in a delegated answer of "
            f"{root.__name__}: rename one of them"
        )
    registered.append(found)
    for extended in entity.__mro__[1:]:
        others = (one for one in BELOW.get(extended, ()) if one.entity is not entity)
        BELOW[extended] = [*others, found]
    return found


def under(entity: type) -> list[EntityExtension]:
    """The extensions that add to `entity` or to what it extends: every one below it, not itself.

    under(Move)          →  [MoveDelivery, MoveTracking, MoveFiscal]
    under(MoveDelivery)  →  [MoveTracking]
    """
    return list(BELOW.get(entity, ()))


def root_of(entity: type) -> type:
    """The entity at the top of the chain `entity` is in; `entity` itself when it extends none.

    root_of(MoveTracking)  →  Move
    root_of(MoveWhole)     →  Move         a consolidated class of Move and its modules
    root_of(Partner)       →  Partner
    """
    first = MADE_OF.get(entity, (entity,))[0]
    for extended in first.__mro__:
        if any(one.entity is first for one in EXTENSIONS.get(extended, ())):
            return extended
    return first


def above(entity: type) -> list[type]:
    """The classes `entity` extends, the nearest first and its root last: what a stored record is
    until the module of `entity` takes it up. None for an entity that extends none.

    above(MoveTracking)  →  [MoveDelivery, Move]
    above(Move)          →  []
    above(MoveWhole)     →  []            a consolidated class reads every record of its core
    """
    root = root_of(entity)
    extended = {root, *(one.entity for one in EXTENSIONS.get(root, ()))}
    return [one for one in entity.__mro__[1:] if one in extended]


def classes_of(entity: type) -> list[type]:
    """The classes a record of `entity` is read as: itself first, what extends it, and the
    consolidated classes made of any of them.

    classes_of(Move)          →  [Move, MoveDelivery, MoveTracking, MoveFiscal, MoveWhole]
    classes_of(MoveDelivery)  →  [MoveDelivery, MoveTracking, MoveWhole]
    classes_of(Partner)       →  [Partner]
    """
    classes = [entity, *(one.entity for one in under(entity))]
    consolidated = [
        whole for whole, parts in MADE_OF.items() if any(one in classes for one in parts)
    ]
    return [*classes, *consolidated]


def chain(root: type, within: type) -> list[EntityExtension]:
    """The extensions of `root` that are `within` or extend it, the deepest first: the ones a read
    starting at `within` chooses among."""
    return sorted(
        (one for one in EXTENSIONS.get(root, []) if issubclass(one.entity, within)),
        key=lambda one: -one.depth,
    )


def owner_of(entity: type, field: str) -> EntityExtension | None:
    """The extension below `entity` that adds `field`; `None` when it is the entity's own."""
    return next((one for one in under(entity) if field in one.fields), None)


def class_for(entity: type, names: set[str]) -> type:
    """The class a record is created as when it carries these fields: `entity` itself, or the
    deepest extension of it that holds them all.

        class_for(Move, {"number"})            →  Move
        class_for(Move, {"number", "route"})   →  MoveDelivery
        class_for(Move, {"route", "carrier"})  →  MoveTracking          one chain holds both
        class_for(Move, {"route", "cufd"})     →  refused               siblings: no one class
    """
    needed = [one for name in names if (one := owner_of(entity, name)) is not None]
    if not needed:
        return entity
    deepest = max(needed, key=lambda one: len(one.entity.__mro__))
    apart = sorted(
        {one.entity.__name__ for one in needed if not issubclass(deepest.entity, one.entity)}
    )
    if apart:
        belonging = sorted(names & {field for one in needed for field in one.fields})
        raise exceptions.InvalidValue(
            f"{', '.join(belonging)} belong to {deepest.entity.__name__} and "
            f"{', '.join(apart)}, which no one class holds: write them apart, or map a "
            "Consolidated record for whoever needs them together",
            (belonging[0],),
        )
    return deepest.entity


def overlay(entity: type, field: str, changes: dict[str, Any]) -> None:
    """A module's say on how a field of `entity` is shown: its label, its help, whether a form
    asks for it or shows it read-only. Hints, like the ones the class declares; the last module to
    say a thing wins. Anything else about a field belongs to the core and is refused."""
    unknown = sorted(set(changes) - set(OVERLAYABLE))
    if unknown:
        raise exceptions.ClientError(
            f"a module may change how {entity.__name__}.{field} is shown ({', '.join(OVERLAYABLE)}), "
            f"not {', '.join(unknown)}: that is the core's"
        )
    OVERLAYS.setdefault(entity, {}).setdefault(field, {}).update(changes)
