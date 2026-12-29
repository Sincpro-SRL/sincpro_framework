"""The published contract of every entity a FastAPI route answers, and the definitions its URL
parameters share, in the document FastAPI writes — each written once, under `components/schemas`.

FastAPI describes a response from its pydantic schema, which reads an entity off the dataclass and
knows nothing of what the framework says beyond it. Each route the gateway adds carries the
contracts of the entities it answers (`x-sincpro-contracts`, `CarriedContracts`);
`contracted_document` lifts them into `components/schemas` in place of what pydantic wrote, so the
FastAPI wire publishes each model as the REST, JSON-RPC and MCP wires do: JSON Schema with
`x-sincpro`, each class under one name (`Components`).

    contracted_document({"paths": {"/sales": {"get": {"x-sincpro-contracts": {…}, …}}},
                         "components": {"schemas": {"Sale": <pydantic's>}}})
        ->  the same, `components/schemas/Sale` the contract, the key gone from the operation
    referenced_document(<19 GET routes, each a `criteria` parameter>)
        ->  `components/schemas/Criteria` once, every parameter a `$ref` to it
"""

from collections.abc import Iterator, Mapping
from itertools import count
from typing import Any

from sincpro_framework.common.naming import definition_names, free_name
from sincpro_framework.ddd.metamodel import contract_of
from sincpro_framework.ddd.metamodel.services.contract import classes_in, entities_in
from sincpro_framework.entrypoints.domain.surface import Operation
from sincpro_framework.entrypoints.infrastructure.components import Components
from sincpro_framework.introspection.schemas import COMPONENTS, pointed

CONTRACTS = "x-sincpro-contracts"
"""Where a route carries the contracts of what it answers (`contracts`), and the class behind each
name in what it is `sent` and what it `answered`, until the document lifts them."""

DEFINITIONS = "x-sincpro-definitions"
"""Where a route carries the definitions its URL parameters point at (`#/$defs/X`), until the
document lifts them."""

PARAMETER = "-Parameter"
"""What tells a definition the URL parameters use from another class of the same name."""


def _shape(schema: Any) -> Any:
    """`schema` without what only the framework says of a class — that a text is a decimal
    (`ContractSchema`) —, to tell whether two descriptions are of one class.

        _shape({"type": "string", "format": "decimal"})  ->  {"type": "string"}
        _shape({"default": {"format": "decimal"}})       ->  the same: a value, not a schema
    """
    if isinstance(schema, dict):
        decimal = schema.get("type") == "string" and schema.get("format") == "decimal"
        return {
            key: _shape(value)
            for key, value in schema.items()
            if not (decimal and key == "format")
        }
    if isinstance(schema, list):
        return [_shape(one) for one in schema]
    return schema


def _suffixes() -> Iterator[str]:
    """What follows a definition's name, in the order it is tried: nothing, then a suffix that
    says where it is used, as FastAPI's own `-Input` and `-Output` do.

        _suffixes()  ->  "", "-Parameter", "-Parameter-2", "-Parameter-3", …
    """
    yield ""
    yield PARAMETER
    for number in count(2):
        yield f"{PARAMETER}-{number}"


def inlined(schema: Any, defs: Mapping[str, Any], seen: frozenset[str] = frozenset()) -> Any:
    """`schema` with each `#/$defs/X` replaced by X itself — what a plain parameter holds, its
    enum written in place. A model that contains itself stays an open object."""
    if isinstance(schema, dict):
        reference = schema.get("$ref")
        if isinstance(reference, str) and reference.startswith("#/$defs/"):
            name = reference.rsplit("/", 1)[-1]
            if name in seen or name not in defs:
                return {"type": "object", "title": name}
            return inlined(defs[name], defs, seen | {name})
        return {key: inlined(value, defs, seen) for key, value in schema.items()}
    if isinstance(schema, list):
        return [inlined(one, defs, seen) for one in schema]
    return schema


class CarriedContracts:
    """What the routes of one build carry (`CONTRACTS`), each entity's contract written once: many
    routes concern one entity. All of it text, the same at every start: a document nobody lifts it
    from is still JSON, and says no more of the process than its classes' names."""

    def __init__(self) -> None:
        """Nothing met yet: a build numbers its classes from its own first route."""
        self._names: dict[Any, str] = {}
        self._taken: set[str] = set()
        self._contracts: dict[type, dict[str, Any]] = {}

    def _named(self, annotation: Any, contracts: bool) -> dict[str, str]:
        """The class behind each definition of `annotation` (`classes_in`), by its name with its
        module before it — how FastAPI writes it when another class shares the name —, numbered
        when another call of the same function made one too.

            _named(ResponseCourse, False)
                ->  {"ResponseCourse": "courses__domain__ResponseCourse",
                     "Session": "courses__domain__Session", …}
        """
        classes = classes_in(annotation, contracts)
        for one in classes.values():
            if one not in self._names:
                self._names[one] = free_name(definition_names(one)[1], self._taken)
                self._taken.add(self._names[one])
        return {name: self._names[one] for name, one in classes.items()}

    def _contract_of(self, entity: type) -> dict[str, Any]:
        """The contract of `entity`, with the class behind each name it defines."""
        if entity not in self._contracts:
            self._contracts[entity] = {
                "name": entity.__name__,
                "schema": contract_of(entity),
                "classes": self._named(entity, contracts=True),
            }
        return self._contracts[entity]

    def by(self, operation: Operation, sent: Any, answered: Any) -> dict[str, Any]:
        """What a route of `operation` carries: the contract of each entity it belongs to — a
        read's (`Get[Project, …]`) is named by its DTO, even when `execute` declares no answer —,
        then of the ones its answer reaches; and the classes FastAPI writes of the body it is
        `sent`, `None` for one read from its URL, and of what it is `answered` as."""
        entities = [*operation.entities, *entities_in(operation.response, set())]
        return {
            "context": operation.alias,
            "contracts": [self._contract_of(one) for one in dict.fromkeys(entities)],
            "sent": self._named(sent, contracts=False),
            "answered": self._named(answered, contracts=False),
        }


def contracted_document(document: dict[str, Any]) -> dict[str, Any]:
    """The document with each entity a route answers described by its contract.

    Context: FastAPI gives a class its name, or its module's before it when two share it, and
    writes nothing of an entity no route declares it answers. A contract goes where FastAPI wrote
    that very class; one it did not write takes a name of its own (`Components`), never one that
    describes another class.

    1. Each operation's `x-sincpro-contracts` popped, and the name FastAPI gave each class it is
       sent or answers held.
    2. Per operation:
       2.1 each contract under `components/schemas`, every pointer moved there;
       2.2 `x-sincpro-entities` and the tags saying those names;
       2.3 a body the framework wrote (`_body_without`) pointing at the classes it is sent.
    Final: the document; running it twice changes nothing.
    """
    schemas = document.setdefault("components", {}).setdefault("schemas", {})
    carrying = [
        (operation, operation.pop(CONTRACTS))
        for item in document.get("paths", {}).values()
        for operation in item.values()
        if isinstance(operation, dict) and CONTRACTS in operation
    ]
    components = Components(*schemas)
    for _, carried in carrying:
        for name, described in (*carried["sent"].items(), *carried["answered"].items()):
            component = described if described in schemas else name
            if component in schemas:
                components.hold(described, component)
    for operation, carried in carrying:
        names: dict[str, str] = {}
        for one in carried["contracts"]:
            published = components.register(
                one["name"], one["schema"], one["classes"], carried["context"]
            )
            names.setdefault(one["name"], published)
        for said in ("x-sincpro-entities", "tags"):
            if said in operation:
                operation[said] = [names.get(one, one) for one in operation[said]]
        if carried["sent"]:
            operation["requestBody"] = pointed(
                operation["requestBody"],
                {
                    f"{COMPONENTS}{name}": f"{COMPONENTS}{one if one in schemas else name}"
                    for name, one in carried["sent"].items()
                },
            )
    schemas.update(components.schemas)
    return document


def referenced_document(document: dict[str, Any]) -> dict[str, Any]:
    """The document with each definition a route's URL parameters point at written once, under
    `components/schemas` — criteria's schema once, not once in every parameter of every route.

        criteria's `Item`, and no other class of that name  ->  `Item`
        … and a project's `Item` in some body               ->  `Item` the project's,
                                                                `Item-Parameter` criteria's

    Context: the definitions of one operation point at each other, so they are written together,
    under one suffix: `Criteria` beside an `Item` that is not its own would describe a filter by
    the line of an order.

    1. Per operation, its `x-sincpro-definitions` popped.
    2. The first suffix (`_suffixes`) under which each name is free, or held by the same class
       (`_shape`) — FastAPI's, from a body, or another route's.
    3. Written there, as the framework describes them, and the operation's parameters pointed
       at them.
    Final: the document; running it twice changes nothing.
    """
    schemas = document.setdefault("components", {}).setdefault("schemas", {})
    for item in document.get("paths", {}).values():
        for operation in item.values():
            if not isinstance(operation, dict) or DEFINITIONS not in operation:
                continue
            definitions = operation.pop(DEFINITIONS)
            for suffix in _suffixes():
                pointers = {name: f"{COMPONENTS}{name}{suffix}" for name in definitions}
                written = {
                    f"{name}{suffix}": pointed(one, pointers)
                    for name, one in definitions.items()
                }
                if all(
                    _shape(schemas.get(name, one)) == _shape(one)
                    for name, one in written.items()
                ):
                    schemas.update(written)
                    operation["parameters"] = pointed(operation["parameters"], pointers)
                    break
    return document
