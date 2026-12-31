"""What a published document defines once and every operation in it points at — the
`components/schemas` of an OpenAPI or an OpenRPC document —, each class under one name.

    components = Components()
    components.register("Session", <who is signed in>, {"Session": accounts.Session}, "accounts")
        ->  "Session"
    components.register("Session", <a day's class>, {"Session": courses.Session}, "courses")
        ->  "courses.Session"

Context: a class's name means one class inside its bounded context, and one document joins every
one a service publishes, each under its alias. Which class a definition describes is read off
the types it was written from (`classes_in`), never guessed from its text: one class may be
described in two ways — by the contract of the entity that holds it, by a DTO that holds it too
— and two classes in one.
"""

import json
from collections.abc import Mapping
from typing import Any

from sincpro_framework.common.naming import free_name
from sincpro_framework.ddd.metamodel import contract_of
from sincpro_framework.ddd.metamodel.services.contract import classes_in
from sincpro_framework.introspection.schemas import COMPONENTS, DEFINITIONS, pointed


class Components:
    """The schemas of one document by name, and the name each class has in it."""

    def __init__(self, *taken: str) -> None:
        """`taken`: the names the document gives to what it writes itself — `Error`, the envelope
        of every failure —, which describe no class registered here."""
        self.schemas: dict[str, Any] = {}
        self._taken: set[str] = set(taken)
        self._names: dict[Any, str] = {}
        self._entities: dict[type, str] = {}

    def hold(self, described: Any, published: str) -> None:
        """The document has `described` already, as `published`: what is registered of that class
        goes there."""
        self._names[described] = published
        self._taken.add(published)

    def _name_of(self, name: str, described: Any, alias: str) -> str:
        """The name of `described` in the document, the same one every time: `name`; when another
        class has it, the first free of `courses.Session`, `courses.Session-2`, …"""
        if described not in self._names:
            qualified = free_name(f"{alias}.{name}", self._taken)
            self.hold(described, qualified if name in self._taken else name)
        return self._names[described]

    def _define(
        self, definitions: Mapping[str, Any], classes: Mapping[str, Any], alias: str
    ) -> dict[str, str]:
        """The name each of `definitions` has in the document, every one written there — the
        first description of a class stays —, pointing at the others where they are. One whose
        class is not in `classes` is told apart by what it says, inside its bounded context: a
        list an operation answers, two classes that one function makes."""
        names = {
            name: self._name_of(
                name,
                (
                    classes[name]
                    if name in classes
                    else json.dumps([alias, name, definition], sort_keys=True)
                ),
                alias,
            )
            for name, definition in definitions.items()
        }
        pointers = {name: f"{COMPONENTS}{published}" for name, published in names.items()}
        for name, definition in definitions.items():
            if names[name] not in self.schemas:
                self.schemas[names[name]] = pointed(definition, pointers)
        return names

    def lift(
        self, schema: Mapping[str, Any], classes: Mapping[str, Any], alias: str
    ) -> dict[str, Any]:
        """`schema` without its `$defs`, which the document holds now, pointing at them there.

        lift({"properties": {"session": {"$ref": "#/$defs/Session"}}, "$defs": {…}},
             {"Session": courses.Session}, "courses")
            ->  {"properties": {"session": {"$ref": "#/components/schemas/courses.Session"}}}
        """
        names = self._define(schema.get("$defs") or {}, classes, alias)
        own = {key: value for key, value in schema.items() if key != "$defs"}
        return pointed(own, {name: f"{COMPONENTS}{one}" for name, one in names.items()})

    def register(
        self, name: str, schema: Mapping[str, Any], classes: Mapping[str, Any], alias: str
    ) -> str:
        """The name `schema` has in the document, written there with everything it defines."""
        own = {key: value for key, value in schema.items() if key != "$defs"}
        definitions = dict(schema.get("$defs") or {})
        if own != {"$ref": f"{DEFINITIONS}{name}"}:
            definitions[name] = own
        return self._define(definitions, classes, alias)[name]

    def register_entity(self, entity: type, alias: str) -> str:
        """The name `entity` has in the document, its contract written there once: an operation
        belongs to it whether or not its answer says so, and many do."""
        if entity not in self._entities:
            self._entities[entity] = self.register(
                entity.__name__, contract_of(entity), classes_in(entity), alias
            )
        return self._entities[entity]
