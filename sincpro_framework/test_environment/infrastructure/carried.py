"""`carried_as_json`: the type an operation of the proxy declares for an argument that holds bytes —
which JSON does not. `written_as_json`: the same for what it answers.

    carried_as_json(bytes | None)     ->  base64 text on the wire, bytes for the function
    carried_as_json(list[bytes])      ->  the same, one by one
    carried_as_json(Scan)             ->  the JSON of a Scan, its bytes as base64 text too
    carried_as_json(int)              ->  int

Context: a dependency that prints a document or reads a file answers bytes. A patch of it is
an operation like any other, and one such method must not keep the whole proxy from starting.
"""

import base64
import binascii
from collections.abc import Callable, Mapping
from functools import partial, reduce
from operator import or_
from types import GenericAlias, UnionType
from typing import Annotated, Any, Union, get_args, get_origin

from pydantic import BeforeValidator, PlainSerializer, TypeAdapter, WithJsonSchema

from sincpro_framework.entrypoints.infrastructure.json_schema import is_binary_free
from sincpro_framework.test_environment.domain.json_values import json_values


def _decoded(value: Any) -> Any:
    """The bytes of a base64 text; refused when it is none."""
    if isinstance(value, (bytes, bytearray)):
        return value
    if not isinstance(value, str):
        raise ValueError(f"bytes travel as base64 text, not as {type(value).__name__}")
    try:
        return base64.b64decode(value, validate=True)
    except binascii.Error as error:
        raise ValueError(f"bytes travel as base64 text: {error}") from error


def _encoded(value: Any) -> Any:
    """`value` with every bytes in it as base64 text."""
    if isinstance(value, (bytes, bytearray)):
        return base64.b64encode(value).decode()
    if isinstance(value, Mapping):
        return {key: _encoded(one) for key, one in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_encoded(one) for one in value]
    return value


def _decoded_inside(schema: Mapping[str, Any], defined: Mapping[str, Any], value: Any) -> Any:
    """The JSON `value` with the bytes its `schema` names decoded; `defined` are the schemas it
    refers to by name."""
    if "$ref" in schema:
        schema = defined[schema["$ref"].rsplit("/", 1)[-1]]
    if value is None:
        return None
    if schema.get("format") == "binary":
        return _decoded(value)
    for option in (*schema.get("anyOf", ()), *schema.get("oneOf", ())):
        found = _decoded_inside(option, defined, value)
        if found != value:
            return found
    if isinstance(value, dict):
        others = schema.get("additionalProperties")
        named = schema.get("properties", {})
        return {
            key: _decoded_inside(
                named.get(key, others if isinstance(others, dict) else {}), defined, one
            )
            for key, one in value.items()
        }
    if isinstance(value, list):
        placed, items = schema.get("prefixItems", []), schema.get("items")
        rest = items if isinstance(items, dict) else {}
        return [
            _decoded_inside(placed[at] if at < len(placed) else rest, defined, one)
            for at, one in enumerate(value)
        ]
    return value


Base64 = Annotated[
    Any,
    BeforeValidator(_decoded),
    PlainSerializer(_encoded),
    WithJsonSchema({"type": "string", "format": "base64"}),
]
"""Bytes on a JSON wire. Declared over `Any`: a gateway refuses a field annotated as bytes."""


def carried_as_json(annotation: Any, of_bytes: Any = Base64) -> Any:
    """`annotation` as a JSON wire carries it: itself when it holds no bytes.

    1. Bytes are `of_bytes`: base64 text.
    2. A union or a container is the same one of what it holds, carried.
    Final: a model that holds bytes is its JSON, untyped, validated as that model.
    """
    if annotation in (bytes, bytearray):
        return of_bytes
    origin, arguments = get_origin(annotation), get_args(annotation)
    if origin in (Union, UnionType):
        return reduce(or_, (carried_as_json(one, of_bytes) for one in arguments))
    if origin in (list, set, frozenset, tuple, dict):
        carried = tuple(carried_as_json(one, of_bytes) for one in arguments)
        return GenericAlias(origin, carried)
    try:
        adapter = TypeAdapter(annotation)
        schema = adapter.json_schema()
        if is_binary_free(schema, annotation):
            return annotation
    except Exception:
        return annotation  # no JSON describes it: whoever publishes it says so

    def read(value: Any) -> Any:
        return adapter.validate_python(
            _decoded_inside(schema, schema.get("$defs", {}), value)
        )

    def written(value: Any) -> Any:
        return json_values(_encoded(adapter.dump_python(value)))

    return Annotated[Any, BeforeValidator(read), PlainSerializer(written)]


def written_as_json(annotation: Any) -> tuple[Any, Callable[[Any], Any]] | None:
    """The type an answer of `annotation` is read as, and what writes one: `None` when it holds no
    bytes, and is answered as it is. What a gateway serializes keeps no metadata of its type, so
    the value is written before it gets there.

        written_as_json(bytes)    ->  (str, b"\\xff" -> "/w==")
    """
    carried = carried_as_json(annotation)
    if carried is annotation or carried == annotation:
        return None
    adapter = TypeAdapter(carried)
    return carried_as_json(annotation, str), partial(adapter.dump_python, mode="json")
