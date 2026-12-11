"""A to-many declared `EntityCollection[X]` — the type the framework recommends — inside a
response, as a field of its own or of an entity the response holds.

Context: from pydantic 2.14 (pydantic#13614) a parametrized generic **dataclass** is built field
by field and its own `__get_pydantic_core_schema__` is never asked. `EntityCollection` was one,
and its `meta` names a type imported only for type checkers, so such a response was refused
(«define `Meta`»). It is a plain class now, which pydantic asks for its schema on every version:
this test is what fails if it ever turns back into a dataclass, or pydantic changes the rule
again.
"""

from dataclasses import dataclass, field

import pytest

from sincpro_framework import DataTransferObject
from sincpro_framework.ddd import Entity, EntityCollection


@dataclass
class Line(Entity):
    text: str = ""


@dataclass
class Invoice(Entity):
    lines: EntityCollection[Line] = field(default_factory=EntityCollection)


@dataclass
class ListedInvoice(Entity):
    """A to-many still annotated `list[Line]`: the framework keeps reading and writing it."""

    lines: list["Line"] = field(default_factory=list)


class ResponseLines(DataTransferObject):
    lines: EntityCollection[Line]


class ResponseInvoice(DataTransferObject):
    invoice: Invoice


class ResponseListedInvoice(DataTransferObject):
    invoice: ListedInvoice


def test_a_collection_field_of_a_response_travels_as_its_page():
    answered = ResponseLines(lines=EntityCollection.whole([Line(text="a"), Line(text="b")]))

    assert isinstance(answered.lines, EntityCollection)
    assert [one["text"] for one in answered.model_dump(mode="json")["lines"]["items"]] == [
        "a",
        "b",
    ]


def test_an_entity_with_a_collection_travels_inside_a_response():
    invoice = Invoice(lines=EntityCollection.whole([Line(text="a")]))

    dumped = ResponseInvoice(invoice=invoice).model_dump(mode="json")["invoice"]["lines"]

    assert set(dumped) == {"items", "count", "cursor"}
    assert [one["text"] for one in dumped["items"]] == ["a"]


def test_a_list_annotated_to_many_holding_a_collection_is_written_as_its_page():
    """What a read leaves in a `list[Line]` field is an `EntityCollection`: written as its page —
    the same three keys a declared one writes —, never refused as an unknown type."""
    invoice = ListedInvoice(lines=EntityCollection.whole([Line(text="a")]))  # type: ignore[arg-type]

    with pytest.warns(UserWarning):
        dumped = ResponseListedInvoice(invoice=invoice).model_dump(mode="json")["invoice"][
            "lines"
        ]

    assert set(dumped) == {"items", "count", "cursor"}
    assert [one["text"] for one in dumped["items"]] == ["a"]


def test_a_list_annotated_to_many_holding_a_list_is_written_as_a_list():
    invoice = ListedInvoice(lines=[Line(text="a")])

    dumped = ResponseListedInvoice(invoice=invoice).model_dump(mode="json")["invoice"][
        "lines"
    ]

    assert [one["text"] for one in dumped] == ["a"]
