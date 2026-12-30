"""The published contract of an entity: one JSON Schema 2020-12 object, with what the framework
says beyond JSON Schema under one `x-sincpro` object per schema and per property.

    rendered(description_of(Sale, facts), fingerprint)
        ->  {"type": "object", "title": "Sale",
             "properties": {"total": {"type": "string", "format": "decimal",
                                      "x-sincpro": {"type": "number", "widget": "decimal", …}}, …},
             "required": [...],
             "x-sincpro": {"entity": "Sale", "identity": "id", "version": "3f9c…", …}}

Context: OpenAPI 3.1 is this dialect, MCP describes tools in it and any validator reads its
keywords, so the value of a field is checked by any client with the tools it already has; what a
form and a filter need on top — the kind, the widget, the hints and their conditions, how a
relation meets, what a change affects — travels beside it, derived, never declared twice. A
relation points at the related entity's schema (`#/$defs/Customer`), as pydantic writes it.
"""

import dataclasses
import typing
from collections import Counter
from enum import Enum
from functools import lru_cache
from itertools import chain
from typing import Any, get_args, get_origin

import typing_extensions
from pydantic import BaseModel

from sincpro_framework.common.naming import definition_names, free_name
from sincpro_framework.ddd.criteria.domain.criteria import Criteria
from sincpro_framework.ddd.entity import extensions
from sincpro_framework.ddd.entity.entity import Entity
from sincpro_framework.ddd.entity.entity_collection import Count, EntityCollection
from sincpro_framework.ddd.entity.entity_meta import FieldMeta, FieldType, Meta
from sincpro_framework.ddd.value_object import keywords_of

PRIMITIVE: dict[FieldType, dict[str, Any]] = {
    FieldType.TEXT: {"type": "string"},
    FieldType.INTEGER: {"type": "integer"},
    FieldType.NUMBER: {"type": "number"},
    FieldType.BOOLEAN: {"type": "boolean"},
    FieldType.DATE: {"type": "string", "format": "date"},
    FieldType.DATETIME: {"type": "string", "format": "date-time"},
    FieldType.UUID: {"type": "string", "format": "uuid"},
    FieldType.TEXT_LIST: {"type": "array", "items": {"type": "string"}},
    FieldType.TRANSLATED: {"type": "object", "additionalProperties": {"type": "string"}},
}
"""What each kind of field holds, as JSON Schema says it."""

ALIASES = (typing.TypeAliasType, typing_extensions.TypeAliasType)
"""How a named type is written: with Python's own `type` statement, and by a library that serves
versions without it (pydantic's `JsonValue`)."""

SAID = (
    "type",
    "widget",
    "label",
    "help",
    "readonly",
    "default",
    "readonly_when",
    "required_when",
    "visible_when",
    "total",
    "sortable",
    "groupable",
    "aggregates",
    "ops",
    "computed",
    "owner",
    "choice_labels",
    "exact",
    "relation",
    "many",
    "identified_by",
    "parent_field",
    "related_field",
    "navigable",
    "reference",
    "holds",
    "computes",
    "affects",
    "judged_by",
)
"""What a property's `x-sincpro` may say, in this order; what says nothing is left out."""


COUNT: dict[str, Any] = {
    "type": "object",
    "title": "Count",
    "properties": {"value": {"type": "integer"}, "exact": {"type": "boolean"}},
    "required": ["value", "exact"],
}
"""How many a collection holds: `exact`, or a floor — «at least `value`»."""


def _collection(pointed: dict[str, Any], shapes: dict[str, Any]) -> dict[str, Any]:
    """A to-many as a reading answers it: a page of its records — the records, how many there
    are, and the cursor to go on inside this parent — never a bare list, which would say the
    page is all there is.

        {"type": "object", "properties": {"items": {"type": "array", "items": {"$ref": …}},
         "count": {"anyOf": [{"$ref": "#/$defs/Count"}, {"type": "null"}]},
         "cursor": {"anyOf": [{"type": "string"}, {"type": "null"}]}}, "required": ["items"]}

    `Count` is written once under `$defs`, unless an entity holds the name: then in place."""
    count = {"$ref": "#/$defs/Count"} if shapes.setdefault("Count", COUNT) == COUNT else COUNT
    return {
        "type": "object",
        "properties": {
            "items": {"type": "array", "items": pointed},
            "count": {"anyOf": [count, {"type": "null"}]},
            "cursor": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        },
        "required": ["items"],
    }


def _held(field: FieldMeta, shapes: dict[str, Any]) -> dict[str, Any]:
    """What the field holds, as JSON Schema: its primitive, its choices, the keywords of what its
    value object holds, a pointer to the shape it holds inside the record, or to the schema of
    the entity a relational field points at — empty when its value is not described. A key
    (`EntityID[Project]`) holds its primitive: whose it is travels under `x-sincpro.relation`.

    A shape inside the record is written once, under its class's name, in `shapes` — what the
    contract publishes under `$defs`, so a generated type is named `ProjectSnapshot` and two
    fields holding it share it. A name `shapes` already holds with another shape — another class
    of the same name, or an entity's — leaves this one written in place: no pointer ever reaches
    a shape not its own.

    A to-many relation holds a page of its records, as a reading answers it (`_collection`).

    An exact number travels as a text (`"12.50"`), so no numeric keyword is written on it — a
    validator would skip `minimum` on a string, silently; what it holds travels whole under
    `x-sincpro.holds`, the one check that reads it."""
    if field.type is FieldType.EMBEDDED and field.definition is not None:
        name = field.definition.aggregate
        shape = rendered(field.definition, "", shapes)
        if shapes.setdefault(name, shape) == shape:
            shape = {"$ref": f"#/$defs/{name}"}
        return {"type": "array", "items": shape} if field.many else shape
    if field.type.is_relational and field.relation is not None:
        pointed = {"$ref": f"#/$defs/{field.relation}"}
        return _collection(pointed, shapes) if field.many else pointed
    if field.type is FieldType.NUMBER and field.exact:
        return {"type": "string", "format": "decimal"}
    held: dict[str, Any] = dict(PRIMITIVE.get(field.type, {}))
    if field.choices:
        held["enum"] = list(field.choices)
    if field.holds is not None:
        held.update(keywords_of(field.holds))
    return held


def _said(field: FieldMeta) -> dict[str, Any]:
    """What the framework says of the field beyond JSON Schema, as JSON, leaving out what says
    nothing — an empty text, a `False`, an empty list, a `None`."""
    dumped = field.model_dump(mode="json")
    said: dict[str, Any] = {"type": dumped["type"]}
    for name in SAID[1:]:
        value = dumped.get(name)
        if value in (None, False, "", [], {}):
            continue
        said[name] = value
    return said


def _property(field: FieldMeta, shapes: dict[str, Any]) -> dict[str, Any]:
    """One property: what it holds (`_held`), possibly empty when nullable, its title, and
    `x-sincpro` — beside a pointer, so the shape it points at keeps its own."""
    held: dict[str, Any] = _held(field, shapes)
    if field.nullable and held:
        held = {"anyOf": [held, {"type": "null"}]}
    title = field.label.in_() if field.label else ""
    if title:
        held["title"] = title
    held["x-sincpro"] = _said(field)
    return held


@lru_cache(maxsize=None)
def _resolved(declared: type) -> tuple[Any, ...]:
    """What each field of a dataclass holds, its forward references resolved — once: a class does
    not change what it declares."""
    return tuple(typing.get_type_hints(declared).values())


def _held_by(declared: Any) -> tuple[Any, ...]:
    """What each field of a DTO or a dataclass holds, and what a `type` alias stands for; nothing
    of any other class, nor of one with a reference that does not resolve."""
    if isinstance(declared, ALIASES):
        return (declared.__value__,)
    if issubclass(declared, BaseModel):
        return tuple(field.annotation for field in declared.model_fields.values())
    if not dataclasses.is_dataclass(declared):
        return ()
    try:
        return _resolved(declared)
    except Exception:
        return ()


def _defined_by(reached: list[Any], walked: set[Any]) -> list[Any]:
    """Every DTO, dataclass, enum and `type` alias `reached` leads to by what each one declares,
    in the order met: each a definition of its schema. What `walked` holds was met already."""
    defined: list[Any] = []
    for one in reached:
        reached.extend(get_args(one))
        if get_origin(one) is EntityCollection:
            reached.append(Count)
        if not isinstance(one, (type, *ALIASES)) or one in walked:
            continue
        walked.add(one)
        reached.extend(_held_by(one))
        if (
            isinstance(one, ALIASES)
            or dataclasses.is_dataclass(one)
            or issubclass(one, BaseModel | Enum)
        ):
            defined.append(one)
    return defined


def rendered_criteria(criteria: Criteria) -> dict[str, Any]:
    """A criteria as the contract writes it: only the parts that differ from a blank criteria,
    and each field it specifies written the same way — a scalar's is `{}`, as `Specification`
    reads it. What a reader rebuilds the same criteria from, every default filled.

        rendered_criteria(<Project's detail: each field brought as a blank criteria brings it>)
            ->  {"specification": {"channels": {}, "created_at": {}, "issues": {…}, …}}
        rendered_criteria(<Issue's search: title like the text typed>)
            ->  {"selection": {"field": "title", "operator": "like",
                               "value": {"$": "param", "name": "text"}}}

    1. Every part dumped; one equal to a blank criteria's is left out. A part that stays is
       written whole: an expression's every field says what kind of node it is.
    2. The specification: each field's criteria rendered the same way.
    Final: the parts that say something.
    """
    blank = Criteria().model_dump(mode="json")
    written = {
        name: value
        for name, value in criteria.model_dump(mode="json").items()
        if value != blank[name]
    }
    if criteria.specification is not None:
        written["specification"] = {
            name: rendered_criteria(one) for name, one in criteria.specification.root.items()
        }
    return written


def rendered(
    meta: Meta, version: str = "", shapes: dict[str, Any] | None = None
) -> dict[str, Any]:
    """The JSON Schema of a record the description `meta` describes, with its `x-sincpro`.

        rendered(description_of(Size))
            ->  {"type": "object", "title": "Size", "properties": {"width": …}, "required": […],
                 "x-sincpro": {"entity": "Size"}}

    1. Each field as a property (`_property`): what it holds, its title, what the framework says;
       a shape inside the record a pointer to its definition, held in `shapes` — the contract's
       when given, else the `$defs` of this schema.
    2. Required: the fields a form must fill — the hint `required`.
    3. The schema's own `x-sincpro`: the entity, how it is read — its identity, its key, its
       display, its order, and its search and its detail, each criteria with only what it says
       (`rendered_criteria`) —, its title in every language, and the version of its model, when
       given.
    Final: the schema, JSON all through.
    """
    dumped = meta.model_dump(mode="json")
    entity: dict[str, Any] = {"entity": meta.aggregate}
    for name in ("identity", "get_id", "display", "default_order"):
        if dumped.get(name):
            entity[name] = dumped[name]
    for criteria, name in ((meta.search, "search"), (meta.detail, "detail")):
        if criteria is not None:
            entity[name] = rendered_criteria(criteria)
    entity["title"] = dumped["name"]
    if version:
        entity["version"] = version
    held: dict[str, Any] = {} if shapes is None else shapes
    schema: dict[str, Any] = {
        "type": "object",
        "title": meta.name.in_() or meta.aggregate,
        "properties": {name: _property(field, held) for name, field in meta.fields.items()},
        "required": [name for name, field in meta.fields.items() if field.required],
        "x-sincpro": entity,
    }
    if shapes is None and held:
        schema["$defs"] = held
    return schema


def entities_in(annotation: Any, seen: set[Any]) -> list[type]:
    """Every entity `annotation` reaches — itself, a field of a DTO or a dataclass, an argument of
    a generic —, each once, in the order met; `seen` holds every type already walked, so a model
    that reaches itself is walked once.

        entities_in(ResponseSales, set())     ->  [Sale]           # sales: list[Sale]
        entities_in(int, set())               ->  []
    """
    reached: list[type] = []
    for argument in get_args(annotation):
        reached += entities_in(argument, seen)
    if not isinstance(annotation, type) or annotation in seen:
        return reached
    seen.add(annotation)
    if issubclass(annotation, Entity):
        return [*reached, annotation]
    for held in _held_by(annotation):
        reached += entities_in(held, seen)
    return reached


def classes_in(annotation: Any, contracts: bool = True) -> dict[str, Any]:
    """The class behind each definition a schema of `annotation` holds, by the name it has there.

        classes_in(ResponseCourse)
            ->  {"ResponseCourse": ResponseCourse, "Course": Course, "Session": Session, …}
        classes_in(ResponseShipped)         # a sale and its delivery, each with its own `Line`
            ->  {…, "sales__domain__Line": sales.Line, "stock__domain__Line": stock.Line}
        classes_in(Move, contracts=False)   # what pydantic reads off the class: no module's field

    Context: a schema names what it defines by the class's name alone (`#/$defs/Session`). Inside
    one bounded context that is enough; a document that joins several has to know which `Session`
    each one is.

    1. What pydantic defines — each class the fields reach —, named as it does: with its module
       before it when two share a name.
    2. With `contracts`, what only the contract of an entity says (`contract_of`): the fields its
       modules add, how many a collection holds. Each by its name, or with its module before it
       when step 1 gave that name away.
    Final: every class under the name of its definition. Two that one function makes share the
    module too, and pydantic numbers them in the order it meets them: neither is found by it here.
    """
    walked: set[Any] = set()
    declared = _defined_by([annotation], walked)
    added: list[Any] = []
    if contracts:
        for one in chain(declared, added):
            if isinstance(one, type) and issubclass(one, Entity):
                modules = [extension.entity for extension in extensions.under(one)]
                added.extend(_defined_by([Count, *modules], walked))
    sharing = Counter(definition_names(one)[0] for one in declared)
    classes: dict[str, Any] = {}
    for one in declared:
        own, qualified = definition_names(one)
        classes[own if sharing[own] == 1 else qualified] = one
    for one in added:
        own, qualified = definition_names(one)
        classes[own if own not in classes else free_name(qualified, classes)] = one
    return classes
