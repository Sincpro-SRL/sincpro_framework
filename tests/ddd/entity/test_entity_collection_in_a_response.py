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

from sincpro_framework import DataTransferObject
from sincpro_framework.ddd import Entity, EntityCollection


@dataclass
class Line(Entity):
    text: str = ""


@dataclass
class Invoice(Entity):
    lines: EntityCollection[Line] = field(default_factory=EntityCollection)


class ResponseLines(DataTransferObject):
    lines: EntityCollection[Line]


class ResponseInvoice(DataTransferObject):
    invoice: Invoice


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
