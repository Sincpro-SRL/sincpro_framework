"""A JSON Schema is generated once per type, and every caller gets one it may write on.

Pydantic builds a schema afresh on every call, and a service asks for the same Command's from each
gateway's catalog, each route and each document while it starts — the incident was a service of
fifty routes generating its schemas some three hundred times before it answered a request.
"""

from typing import Annotated, Literal

import pytest
from pydantic import BaseModel, Field, TypeAdapter

from sincpro_framework import DataTransferObject
from sincpro_framework.introspection.schemas import json_schema_for, pointed, schema_of


class CommandIssueInvoice(DataTransferObject):
    customer: str
    total: int


def test_a_schema_is_generated_once_per_type(monkeypatch: pytest.MonkeyPatch) -> None:
    class CommandCountedOnce(DataTransferObject):
        total: int

    generated: list[str] = []
    original = CommandCountedOnce.model_json_schema

    def counted(*args, **kwargs):
        generated.append("once")
        return original(*args, **kwargs)

    monkeypatch.setattr(CommandCountedOnce, "model_json_schema", counted)
    for _ in range(3):
        schema_of(CommandCountedOnce)
        json_schema_for(CommandCountedOnce)
    assert generated == ["once"]


def test_a_schema_handed_out_can_be_written_on_without_changing_the_next() -> None:
    first = json_schema_for(CommandIssueInvoice)
    first["properties"].clear()
    first["required"].append("nothing")
    assert set(json_schema_for(CommandIssueInvoice)["properties"]) == {"customer", "total"}
    assert schema_of(CommandIssueInvoice)["required"] == ["customer", "total"]


def test_each_reference_template_is_its_own_schema() -> None:
    class Line(BaseModel):
        sku: str

    class CommandWithLines(DataTransferObject):
        lines: list[Line]

    plain = schema_of(CommandWithLines)
    for_openapi = schema_of(CommandWithLines, "#/components/schemas/{model}")
    assert plain["properties"]["lines"]["items"] == {"$ref": "#/$defs/Line"}
    assert for_openapi["properties"]["lines"]["items"] == {
        "$ref": "#/components/schemas/Line"
    }


def test_a_model_whose_reference_resolves_later_is_described_with_it() -> None:
    class CommandShip(DataTransferObject):
        to: "Address"  # noqa: F821 — declared below, on purpose

    assert json_schema_for(CommandShip) == {"type": "object", "title": "CommandShip"}

    class Address(BaseModel):
        street: str

    CommandShip.model_rebuild(_types_namespace={"Address": Address})
    assert "street" in json_schema_for(CommandShip)["$defs"]["Address"]["properties"]


def test_every_pointer_at_a_definition_moves_with_it_a_discriminators_too() -> None:
    """The incident: a union told apart by a field names its members twice — a `$ref` each, and
    the discriminator's `mapping` —, and only the first moved: the document a service publishes
    pointed at definitions it did not have."""

    class Card(BaseModel):
        kind: Literal["card"] = "card"

    class Transfer(BaseModel):
        kind: Literal["transfer"] = "transfer"

    class CommandPay(DataTransferObject):
        by: Annotated[Card | Transfer, Field(discriminator="kind")]

    schema = schema_of(CommandPay)
    moved = pointed(
        schema["properties"]["by"], {"Card": "#/x/Card", "Transfer": "#/x/Transfer"}
    )

    assert moved["oneOf"] == [{"$ref": "#/x/Card"}, {"$ref": "#/x/Transfer"}]
    assert moved["discriminator"]["mapping"] == {
        "card": "#/x/Card",
        "transfer": "#/x/Transfer",
    }
    assert schema == schema_of(CommandPay)  # the one it was given, untouched


def test_a_value_that_reads_like_a_pointer_is_no_pointer() -> None:
    class Line(BaseModel):
        sku: str

    class CommandDescribe(DataTransferObject):
        line: Line
        about: Literal["#/$defs/Line"] = "#/$defs/Line"

    moved = pointed(schema_of(CommandDescribe), {"Line": "#/x/Line"})["properties"]

    assert moved["line"] == {"$ref": "#/x/Line"}
    assert (moved["about"]["const"], moved["about"]["default"]) == ("#/$defs/Line",) * 2


def test_a_pointer_at_a_definition_no_place_was_given_for_stays() -> None:
    assert pointed(
        {"items": [{"$ref": "#/$defs/Line"}]}, {"Invoice": "#/models/Invoice"}
    ) == {"items": [{"$ref": "#/$defs/Line"}]}


class Folder(DataTransferObject):
    """Points at itself, as a criteria does."""

    inside: "Folder | None" = None


class CommandMoveFile(DataTransferObject):
    to: Folder


class CommandArchive(DataTransferObject):
    to: Folder
    """Where it is archived."""
    also: list[Annotated[Folder, Field(description="A copy.")]] = []


def test_what_one_class_says_of_its_field_is_never_anothers() -> None:
    """The incident: a client's contract changed once somebody asked for `/openapi.json`. FastAPI
    describes each field of a body on its own, and of a class that points at itself pydantic
    writes the description on the one reference every class shares."""
    TypeAdapter(Annotated[Folder, Field(description="said by somebody else")])

    assert schema_of(CommandMoveFile)["properties"]["to"] == {"$ref": "#/$defs/Folder"}
    archived = schema_of(CommandArchive)["properties"]
    assert archived["to"]["description"] == "Where it is archived."
    assert archived["also"]["items"] == {"$ref": "#/$defs/Folder", "description": "A copy."}
