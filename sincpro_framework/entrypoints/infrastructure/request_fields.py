"""The fields of a DTO in an HTTP request: which ones a query string carries as themselves, how the rest are
read back, and which ones came where their route does not read them.

    GET /billing/invoices?status=open&criteria={"pagination": {"limit": 5}}
        status      a plain value, as it is written
        criteria    anything else, as JSON — the form `pack()` of `@sincpro/criteria` writes

Context: a field travels in one place, the one its method reads: a `GET` and a `DELETE` read the URL, every
other method the body. One sent in the other place is refused, naming it (`out_of_place`) — never dropped in
silence, since a `dry_run` dropped so runs the very write it was meant to rehearse. No web library is needed
here: what writes a client reads `is_plain` too.
"""

import json
from collections.abc import Collection, Mapping
from typing import Any

from sincpro_framework.entrypoints.domain import exceptions
from sincpro_framework.entrypoints.domain.layers import Scalar

PLAIN_TYPES = {"string", "integer", "number", "boolean"}


def is_plain(schema: Mapping[str, Any], definitions: Mapping[str, Any] | None = None) -> bool:
    """A field the query string carries as itself: a string, a number, a boolean, an enum of
    them, or an optional one. Anything else travels as JSON.

        is_plain({"type": "integer"})                                     ->  True
        is_plain({"anyOf": [{"type": "string"}, {"type": "null"}]})       ->  True
        is_plain({"$ref": "#/$defs/ExportFormat"}, <$defs>)              ->  True   a StrEnum
        is_plain({"type": "array", "items": {"type": "string"}})          ->  False

    A union is plain only when every member is — `null` aside. A field pointing at a definition
    is what the definition is, read from `definitions` (the schema's `$defs`).
    """
    reference = schema.get("$ref")
    if isinstance(reference, str) and definitions:
        schema = definitions.get(reference.rsplit("/", 1)[-1], schema)
    if schema.get("type") in PLAIN_TYPES or "enum" in schema or "const" in schema:
        return True
    options = schema.get("anyOf") or schema.get("oneOf")
    if options:
        return all(one.get("type") == "null" or is_plain(one, definitions) for one in options)
    return False


def payload_from_query(query: Mapping[str, str], schema: Mapping[str, Any]) -> Scalar:
    """The DTO's values out of a query string — each plain field as it came, pydantic coercing
    it; any other decoded from JSON. A name the DTO does not have is left for validation to
    refuse.

        payload_from_query({"status": "open", "tags": '["a","b"]'}, <schema>)
        ->  {"status": "open", "tags": ["a", "b"]}
        payload_from_query({"tags": "a,b"}, <schema>)
        ->  InvalidRequest: tags is not JSON: Expecting value

    1. The schema's properties.
    2. For each query value:
       2.1 a name the DTO does not have, or a plain field (`is_plain`): passed as it came;
       2.2 any other: decoded from JSON — refused as `InvalidRequest` (400) when it is not.
    Final: the payload, still to be validated as the DTO.
    """
    properties = schema.get("properties") or {}
    payload: dict[str, Any] = {}
    for name, value in query.items():
        field_schema = properties.get(name)
        if field_schema is None or is_plain(field_schema, schema.get("$defs")):
            payload[name] = value
            continue
        try:
            payload[name] = json.loads(value)
        except json.JSONDecodeError as error:
            raise exceptions.InvalidRequest(f"{name} is not JSON: {error.msg}") from error
    return payload


def out_of_place(
    fields: Collection[str], from_url: bool, query: Mapping[str, str], body: bytes
) -> list[str]:
    """The DTO's fields a request sent where its route does not read them — in the body of a
    route that reads the URL, in the query string of one that reads the body.

        out_of_place({"id", "dry_run"}, True, {}, b'{"dry_run": true}')        ->  ["dry_run"]
        out_of_place({"id", "dry_run"}, False, {"dry_run": "true"}, b"{}")     ->  ["dry_run"]
        out_of_place({"id", "dry_run"}, True, {"dry_run": "true"}, b"")        ->  []
        out_of_place({"total"}, False, {"utm_source": "mail"}, b"{}")          ->  []

    Context: only a field of the DTO counts. A body that is no JSON object carries no field, and
    a query parameter of another name is no field of it, so neither is refused.
    """
    if not from_url:
        return sorted(name for name in query if name in fields)
    try:
        sent = json.loads(body) if body.strip() else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        return []
    return sorted(name for name in sent if name in fields) if isinstance(sent, dict) else []
