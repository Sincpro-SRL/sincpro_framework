"""The FastAPI wire's document stays light and is tagged: a JSON parameter points at its
definitions, written once under `components/schemas` — criteria's schema in every parameter of
every route made a 44 MB document —, whatever FastAPI wrote there under the same names; and
`/openapi.json` answers its `ETag`, `304` to a client that holds it.
"""

import types
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Criteria,
    Entity,
    EntityReads,
    Query,
    ResponsePaginatedQuery,
    Search,
)
from sincpro_framework.entrypoints import FastApiGateway
from sincpro_framework.entrypoints.entrypoint.decorators import rest


@dataclass(kw_only=True)
class Issue(Entity):
    title: str = ""


class ResponseIssues(ResponsePaginatedQuery):
    issues: list[Issue]


class CommandCloseIssues(DataTransferObject):
    """Takes a criteria in its body: FastAPI describes criteria's models by itself."""

    criteria: Criteria


class Item(DataTransferObject):
    """The line of an order: a project's own class, named as one criteria is made of."""

    product: str
    quantity: int


class CommandPlaceOrder(DataTransferObject):
    items: list[Item]


class ResponseCount(DataTransferObject):
    count: int


def _lists(count: int) -> UseFramework:
    """A tracker with `count` lists of issues, each a `GET` with its criteria."""
    bus = UseFramework("tracker", log_after_execution=False)
    bus.add_dependency("repository", MemoryRepository())
    for number in range(count):
        command = types.new_class(
            f"QueryListIssues{number}", (Search[Issue, ResponseIssues],)
        )
        handler = types.new_class(f"IssueReads{number}", (EntityReads[Issue],))
        bus.feature(command)(rest.get(f"/issues/list-{number}")(handler))
    return bus


def _closing_by_criteria(bus: UseFramework) -> UseFramework:
    """`bus`, with a `POST` that takes a criteria in its body."""

    @bus.feature(CommandCloseIssues)
    @rest.post("/issues/close")
    class CloseIssues(Feature):
        def execute(self, dto: CommandCloseIssues) -> ResponseCount:
            return ResponseCount(count=0)

    return bus


def _placing_orders(bus: UseFramework) -> UseFramework:
    """`bus`, with a `POST` whose body holds the project's own `Item`."""

    @bus.feature(CommandPlaceOrder)
    @rest.post("/orders")
    class PlaceOrder(Feature):
        def execute(self, dto: CommandPlaceOrder) -> ResponseCount:
            return ResponseCount(count=0)

    return bus


def _references(node: Any) -> Iterator[str]:
    """Every definition `node` points at: under a `$ref`, and in a discriminator's `mapping`."""
    if isinstance(node, dict):
        for value in node.values():
            yield from _references(value)
    elif isinstance(node, list):
        for one in node:
            yield from _references(one)
    elif isinstance(node, str) and node.startswith("#/"):
        yield node


def _criteria_of(document: dict[str, Any], number: int) -> str:
    """The component the `criteria` of a list points at."""
    [criteria] = [
        one
        for one in document["paths"][f"/tracker/issues/list-{number}"]["get"]["parameters"]
        if one["name"] == "criteria"
    ]
    return criteria["content"]["application/json"]["schema"]["$ref"].rsplit("/", 1)[-1]


def _holds(document: dict[str, Any], pointer: str) -> bool:
    """Whether every step of `pointer`, from the root of the document, is there."""
    found: Any = document
    for step in pointer.removeprefix("#/").split("/"):
        if not isinstance(found, dict) or step not in found:
            return False
        found = found[step]
    return True


def _unresolved(document: dict[str, Any]) -> list[str]:
    """What the document points at and does not hold."""
    return sorted({one for one in _references(document) if not _holds(document, one)})


def _document(bus: UseFramework) -> dict[str, Any]:
    return TestClient(FastApiGateway([bus]).app()).get("/openapi.json").json()


def test_a_criteria_parameter_points_at_one_definition_every_route_shares():
    document = _document(_lists(3))
    schemas = document["components"]["schemas"]

    for number in range(3):
        [criteria] = [
            one
            for one in document["paths"][f"/tracker/issues/list-{number}"]["get"][
                "parameters"
            ]
            if one["name"] == "criteria"
        ]
        schema = criteria["content"]["application/json"]["schema"]
        assert schema["$ref"] == "#/components/schemas/Criteria"  # its default beside it
    assert "Criteria" in schemas
    assert _unresolved(document) == []


@pytest.mark.parametrize(
    "beside",
    [
        pytest.param(lambda bus: bus, id="the lists alone"),
        pytest.param(_closing_by_criteria, id="a criteria in a body"),
        pytest.param(_placing_orders, id="a class of the project named Item"),
    ],
)
def test_the_document_grows_by_a_route_not_by_a_copy_of_criteria(beside):
    one, nineteen = _document(beside(_lists(1))), _document(beside(_lists(19)))

    grown = len(str(nineteen)) - len(str(one))

    assert (
        grown < 18 * 4_000
    )  # each route its parameters and responses — never criteria again


def test_a_criteria_in_a_body_and_one_in_the_url_are_one_component():
    document = _document(_closing_by_criteria(_lists(2)))
    schemas = document["components"]["schemas"]

    assert [_criteria_of(document, number) for number in range(2)] == ["Criteria"] * 2
    assert schemas["CommandCloseIssues"]["properties"]["criteria"] == {
        "$ref": "#/components/schemas/Criteria"
    }
    assert [name for name in schemas if name.startswith(("Criteria", "Item"))] == [
        "Criteria",
        "Item",
    ]
    assert {"type": "string", "format": "decimal"} in schemas["Item"]["oneOf"][1]["anyOf"]
    assert _unresolved(document) == []


def test_a_class_of_the_project_named_as_one_of_criterias_keeps_its_name_and_its_shape():
    document = _document(_placing_orders(_lists(2)))
    schemas = document["components"]["schemas"]

    assert list(schemas["Item"]["properties"]) == ["product", "quantity"]
    assert schemas["CommandPlaceOrder"]["properties"]["items"]["items"] == {
        "$ref": "#/components/schemas/Item"
    }
    assert [_criteria_of(document, number) for number in range(2)] == [
        "Criteria-Parameter"
    ] * 2
    assert "oneOf" in schemas["Item-Parameter"]  # criteria's own, once for both lists
    assert _unresolved(document) == []


def _by_quantity(bus: UseFramework) -> None:
    """A read whose filter is a `Line` of quantities."""

    class Line(DataTransferObject):
        quantity: int

    class QueryByQuantity(Query):
        line: Line

    @bus.feature(QueryByQuantity)
    @rest.get("/by-quantity")
    class ByQuantity(Feature):
        def execute(self, dto: QueryByQuantity) -> None:
            return None


def _by_price(bus: UseFramework) -> None:
    """A read whose filter is another class named `Line`, of prices."""

    class Line(DataTransferObject):
        price: float

    class QueryByPrice(Query):
        line: Line

    @bus.feature(QueryByPrice)
    @rest.get("/by-price")
    class ByPrice(Feature):
        def execute(self, dto: QueryByPrice) -> None:
            return None


def _by_weight(bus: UseFramework) -> None:
    """A read whose filter is a third class named `Line`, of weights."""

    class Line(DataTransferObject):
        weight: float

    class QueryByWeight(Query):
        line: Line

    @bus.feature(QueryByWeight)
    @rest.get("/by-weight")
    class ByWeight(Feature):
        def execute(self, dto: QueryByWeight) -> None:
            return None


def test_classes_of_one_name_never_point_at_each_others_shape():
    bus = UseFramework("lines", log_after_execution=False)
    _by_quantity(bus)
    _by_price(bus)
    _by_weight(bus)

    document = _document(bus)
    shapes = {}
    for path in ("/lines/by-quantity", "/lines/by-price", "/lines/by-weight"):
        [line] = [
            one
            for one in document["paths"][path]["get"]["parameters"]
            if one["name"] == "line"
        ]
        named = line["content"]["application/json"]["schema"]["$ref"].rsplit("/", 1)[-1]
        shapes[path] = list(document["components"]["schemas"][named]["properties"])

    assert shapes == {
        "/lines/by-quantity": ["quantity"],
        "/lines/by-price": ["price"],
        "/lines/by-weight": ["weight"],
    }


def _by_attributes(name: str, given: dict[str, str]) -> UseFramework:
    """A context with a read whose filter is a `Line` of attributes, `given` by default."""

    class Line(DataTransferObject):
        attributes: dict[str, str] = given

    class QueryByAttributes(Query):
        line: Line

    bus = UseFramework(name, log_after_execution=False)

    @bus.feature(QueryByAttributes)
    @rest.get("/by-attributes")
    class ByAttributes(Feature):
        def execute(self, dto: QueryByAttributes) -> None:
            return None

    return bus


def test_classes_of_one_name_that_differ_in_a_default_keep_each_its_own():
    """`{"format": "decimal"}` as a default is a value, not what a schema says of a decimal."""
    given = {"plain": {}, "decimal": {"format": "decimal"}}
    gateway = FastApiGateway([_by_attributes(name, one) for name, one in given.items()])

    document = TestClient(gateway.app()).get("/openapi.json").json()
    published = {}
    for name in given:
        [line] = [
            one
            for one in document["paths"][f"/{name}/by-attributes"]["get"]["parameters"]
            if one["name"] == "line"
        ]
        named = line["content"]["application/json"]["schema"]["$ref"].rsplit("/", 1)[-1]
        schema = document["components"]["schemas"][named]
        published[name] = schema["properties"]["attributes"]["default"]

    assert published == given


def test_the_document_answers_its_etag_and_304_to_a_client_that_holds_it():
    client = TestClient(FastApiGateway([_lists(2)]).app())

    first = client.get("/openapi.json")
    again = client.get("/openapi.json", headers={"If-None-Match": first.headers["etag"]})
    stale = client.get("/openapi.json", headers={"If-None-Match": '"another"'})

    assert first.status_code == 200 and first.headers["etag"].startswith('"')
    assert (again.status_code, again.headers["etag"], again.content) == (
        304,
        first.headers["etag"],
        b"",
    )
    assert stale.status_code == 200 and stale.json() == first.json()
