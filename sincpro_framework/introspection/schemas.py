"""How any annotation a bus admits is described as JSON Schema — a Command, what it answers, a
`list[...]`, a union —, each entity it reaches as its published contract (`contract_of`): the one
description every discovery document and the metamodel start from.

    json_schema_for(list[Invoice])     ->  {"type": "array", "items": {"$ref": "#/$defs/Invoice"},
                                            "$defs": {"Invoice": <contract_of(Invoice)>, …}}
    adapter(ResponseInvoice)           ->  the one TypeAdapter of it, built once
    pointed(<a schema>, {"Line": "#/components/schemas/Line"})
                                       ->  the same, what it says of `Line` read there

Context: describing a type is no wire's: REST, JSON-RPC, MCP and gRPC publish it, the metamodel
exports it. What only a wire decides — whether a payload may carry bytes — stays with the wires.
"""

import copy
from collections.abc import Mapping
from functools import lru_cache
from typing import Any

from pydantic import BaseModel, TypeAdapter
from pydantic.json_schema import DEFAULT_REF_TEMPLATE, GenerateJsonSchema
from pydantic_core import core_schema

from sincpro_framework.ddd.metamodel import contract_of
from sincpro_framework.ddd.metamodel.services.contract import classes_in, entities_in

DEFINITIONS = "#/$defs/"
"""Where a schema points at a definition of its own: `#/$defs/<name>`."""

COMPONENTS = "#/components/schemas/"
"""Where an OpenAPI or an OpenRPC document holds each of them: `#/components/schemas/<name>`."""


def pointed(node: Any, pointers: Mapping[str, str]) -> Any:
    """`node`, rebuilt, with every pointer at a definition of its own (`#/$defs/<name>`) moved
    where `pointers` says that definition lives; one it does not name stays as it is.

        pointed({"$ref": "#/$defs/Line"}, {"Line": "#/components/schemas/Line"})
            ->  {"$ref": "#/components/schemas/Line"}
        pointed({"discriminator": {"mapping": {"now": "#/$defs/Now"}}},
                {"Now": "#/components/schemas/Now"})
            ->  {"discriminator": {"mapping": {"now": "#/components/schemas/Now"}}}
        pointed({"const": "#/$defs/Line"}, {"Line": "#/components/schemas/Line"})
            ->  {"const": "#/$defs/Line"}           the value a field takes, and no pointer

    Context: a document writes each definition once, in a place of its own, and a schema points
    at it from two keywords: `$ref`, and the `mapping` of a union told apart by a field, which
    names its members again.
    """

    def moved(pointer: Any) -> Any:
        """Where a pointer leads now; a member written in place, whose own were moved already."""
        if not isinstance(pointer, str):
            return pointer
        return pointers.get(pointer.removeprefix(DEFINITIONS), pointer)

    if isinstance(node, list):
        return [pointed(one, pointers) for one in node]
    if not isinstance(node, dict):
        return node
    rebuilt = {key: pointed(value, pointers) for key, value in node.items()}
    if "$ref" in rebuilt:
        rebuilt["$ref"] = moved(rebuilt["$ref"])
    discriminator = rebuilt.get("discriminator")
    if isinstance(discriminator, dict) and isinstance(discriminator.get("mapping"), dict):
        discriminator["mapping"] = {
            value: moved(member) for value, member in discriminator["mapping"].items()
        }
    return rebuilt


def inlined(schema: Any, defs: Mapping[str, Any], seen: frozenset[str] = frozenset()) -> Any:
    """`schema` with each `#/$defs/X` replaced by X itself, its enum written in place: what a plain
    parameter holds, or a definition that stands alone. A model that contains itself stays an open
    object.

        inlined({"$ref": "#/$defs/Status"}, {"Status": {"type": "string", "enum": ["open"]}})
            ->  {"type": "string", "enum": ["open"]}
    """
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


class ContractSchema(GenerateJsonSchema):
    """What pydantic generates, and a decimal said to be one: its text carries
    `"format": "decimal"`, as an entity's contract writes it. Without it a decimal reads like any
    `float | str`, and a client cannot know that `"0.10"` is an amount."""

    def decimal_schema(self, schema: core_schema.DecimalSchema) -> dict[str, Any]:
        """The number-or-text pydantic writes, its text of `format: decimal`."""
        written = super().decimal_schema(schema)
        for one in written.get("anyOf", [written]):
            if one.get("type") == "string":
                one["format"] = "decimal"
        return written


@lru_cache(maxsize=None)
def adapter(annotation: Any) -> TypeAdapter[Any]:
    """A cached Pydantic adapter for any shape the bus admits.

    `TypeAdapter` is what makes a dataclass — an `Entity` is one — a `list[Model]`
    or a `Model | None` validatable and schema-able without being a
    `DataTransferObject`. Building one is expensive; the catalog asks per type,
    not per call.
    """
    return TypeAdapter(annotation)


_generated: dict[tuple[Any, str], tuple[Any, dict[str, Any]]] = {}
"""Each schema `schema_of` generated, by annotation and reference template, with the core schema
it was generated from."""


def schema_of(annotation: Any, ref_template: str = DEFAULT_REF_TEMPLATE) -> dict[str, Any]:
    """The JSON Schema pydantic generates for `annotation` — generated once, a copy answered.

        schema_of(CommandIssueInvoice)        ->  CommandIssueInvoice.model_json_schema(), its
                                                  decimals of `format: decimal`
        schema_of(list[Invoice])              ->  adapter(list[Invoice]).json_schema()
        schema_of(CommandIssueInvoice, "#/components/schemas/{model}")   its refs written so

    Context: pydantic builds a JSON Schema afresh on every call, and one service asks for the same
    Command's many times while it starts — each gateway's catalog, each wire's routes and
    documents. A service of fifty-five routes generated some 380 schemas for 75 classes; once per
    class, building its REST app took 60% less time.

    1. What the annotation is checked by: a model's own core schema, or its cached adapter's.
    2. Generated before from that same core schema: the held one. A model rebuilt since
       (`model_rebuild`, a forward reference resolved) has another, and is generated again.
    3. Generated — a model by its `model_json_schema`, anything else by its adapter — and held
       only once it succeeded: a model whose forward references are still open raises, and is
       asked again next time.
    Final: a deep copy — the caller may write on it.
    """
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        source: Any = annotation.__pydantic_core_schema__
        generate = annotation.model_json_schema
    else:
        checker = adapter(annotation)
        source, generate = checker.core_schema, checker.json_schema
    held = _generated.get((annotation, ref_template))
    if held is None or held[0] is not source:
        held = _generated[(annotation, ref_template)] = (
            source,
            generate(ref_template=ref_template, schema_generator=ContractSchema),
        )
    return copy.deepcopy(held[1])


def contracted(schema: dict[str, Any], annotation: Any) -> dict[str, Any]:
    """`schema` with every entity `annotation` reaches described by its published contract —
    JSON Schema with `x-sincpro` (`contract_of`) — in place of what pydantic read off the class.

        contracted(<ResponseSales' schema>, ResponseSales)
            ->  the same schema, `$defs.Sale` the contract of Sale, `$defs.Customer` the one of
                the entity Sale points at

    1. The entities reached (`entities_in`); none, the schema as it is.
    2. Each one's contract, and what it defines, under `$defs` by the name its class has in this
       schema (`classes_in`): a sale's `Line` is never written over a delivery's. The schema
       itself when it describes the entity.
    Final: one description, whichever wire publishes it.
    """
    entities = entities_in(annotation, set())
    if not entities:
        return schema
    names = {one: name for name, one in classes_in(annotation).items()}
    written = dict(schema)
    defs = dict(written.get("$defs") or {})
    for entity in entities:
        renamed = {name: names[one] for name, one in classes_in(entity).items()}
        contract = pointed(
            contract_of(entity),
            {name: f"{DEFINITIONS}{one}" for name, one in renamed.items()},
        )
        for name, definition in contract.pop("$defs", {}).items():
            defs[renamed.get(name, name)] = definition
        if entity is annotation:
            written = contract
        if entity is not annotation or names[entity] in defs:
            defs[names[entity]] = contract
    if defs:
        written = {**written, "$defs": defs}
    return written


def json_schema_for(annotation: Any) -> dict[str, Any]:
    """JSON Schema for a DTO, a dataclass, `list[...]`, a union — or a fallback.

    A type Pydantic cannot describe (an arbitrary object on an `Any` field, a
    forward reference that never resolved) becomes a bare object rather than an
    exception: the catalog still publishes the method, it just cannot promise
    the shape.

        json_schema_for(list[int])       ->  {"items": {"type": "integer"}, "type": "array"}
        json_schema_for(None)            ->  {"type": "object"}
        json_schema_for(<a type Pydantic cannot describe, named Socket>)
        ->  {"type": "object", "title": "Socket"}

    What pydantic generates (`schema_of`, once per type), with every entity it reaches
    described by its published contract (`contracted`), not by what pydantic reads off the
    dataclass.
    """
    if annotation is None:
        return {"type": "object"}
    try:
        return contracted(schema_of(annotation), annotation)
    except Exception:
        title = getattr(annotation, "__name__", None)
        return {"type": "object", "title": title} if title else {"type": "object"}
