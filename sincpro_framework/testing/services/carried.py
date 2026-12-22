"""`carried_as_json`: the type an operation of the proxy declares for an argument that holds bytes —
which JSON does not. `written_as_json`: the same for what it answers.

    carried_as_json(bytes | None)     ->  base64 text on the wire, bytes for the function
    carried_as_json(list[bytes])      ->  the same, one by one
    carried_as_json(Scan)             ->  the JSON of a Scan, built as a Scan; its bytes as text
    carried_as_json(int)              ->  int

Context: a dependency that prints a document or reads a file answers bytes. Its simulation is
an operation like any other, and one such method must not keep the whole proxy from starting.
"""

import base64
import binascii
from collections.abc import Callable
from functools import partial, reduce
from operator import or_
from types import GenericAlias, UnionType
from typing import Annotated, Any, Union, get_args, get_origin

from pydantic import BeforeValidator, PlainSerializer, TypeAdapter, WithJsonSchema

from sincpro_framework.entrypoints.infrastructure.json_schema import is_binary_free
from sincpro_framework.testing.domain.json_values import json_values


def _decoded(value: Any) -> Any:
    """The bytes of a base64 text; what is no text goes as it is."""
    if not isinstance(value, str):
        return value
    try:
        return base64.b64decode(value, validate=True)
    except binascii.Error as error:
        raise ValueError(f"bytes travel as base64 text: {error}") from error


def _encoded(value: Any) -> Any:
    return (
        base64.b64encode(value).decode() if isinstance(value, (bytes, bytearray)) else value
    )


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
        if is_binary_free(adapter.json_schema(), annotation):
            return annotation
    except Exception:
        return annotation  # no JSON describes it: whoever publishes it says so
    return Annotated[
        Any, BeforeValidator(adapter.validate_python), PlainSerializer(json_values)
    ]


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
