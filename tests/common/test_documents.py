"""A document is the same bytes for the same code, and the fields of a model keep the order they were
declared in."""

import json

from sincpro_framework.common.serialization import document_text, document_version


def contact(*fields: str) -> dict:
    """A document of one model, with these fields declared in this order."""
    return {
        "operations": {"b": {}, "a": {}},
        "models": {"Contact": {"properties": {one: {"type": "string"} for one in fields}}},
    }


def fields_of(text: str) -> list[str]:
    return list(json.loads(text)["models"]["Contact"]["properties"])


def test_the_fields_of_a_model_are_written_as_they_were_declared():
    text = document_text(contact("name", "tax_id", "address"))

    assert fields_of(text) == ["name", "tax_id", "address"]
    assert list(json.loads(text)) == ["models", "operations"]
    assert list(json.loads(text)["operations"]) == ["a", "b"]


def test_a_field_called_as_the_place_of_the_fields_is_one_more():
    slot = {"properties": {"properties": {"type": "object", "additionalProperties": True}}}

    assert json.loads(document_text(slot)) == slot


def test_moving_a_field_is_another_version_and_moving_a_model_is_not():
    declared = contact("name", "address")
    moved = contact("address", "name")
    sorted_otherwise = dict(reversed(declared.items()))

    assert document_version(moved) != document_version(declared)
    assert document_version(sorted_otherwise) == document_version(declared)
    assert document_version({"version": "1", **declared}) == document_version(declared)
