"""A document that joins the bounded contexts of a service says of each class what that class is:
two contexts may each have a `Move`, and whoever reads one's operation never finds the other's
fields. One class is still published once, however many contexts hold it and however they
describe it.
"""

from collections.abc import Callable
from dataclasses import dataclass, field, make_dataclass
from typing import Any

import pytest
from fastapi import FastAPI
from pydantic import JsonValue, create_model

from sincpro_framework import DataTransferObject, Feature, ReadOnly, UseFramework
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Entity,
    EntityCollection,
    EntityReads,
    Get,
    ResponseRecord,
)
from sincpro_framework.entrypoints import FastApiGateway, RestGateway, RpcGateway
from sincpro_framework.entrypoints.adapters.fastapi import install_problem_handlers
from sincpro_framework.entrypoints.entrypoint.decorators import rest, rpc

type Document = dict[str, Any]

EVERY_DOCUMENT = pytest.mark.parametrize(
    "document_of",
    [
        pytest.param(lambda buses: FastApiGateway(buses).app().openapi(), id="FastAPI"),
        pytest.param(lambda buses: RestGateway(buses).openapi(), id="REST"),
        pytest.param(lambda buses: RpcGateway(buses).discover(), id="JSON-RPC"),
    ],
)


@dataclass
class Address:
    """A value object of every context: an order holds it, a quotation is asked for it."""

    street: str = ""
    city: str = ""


@dataclass(kw_only=True)
class Order(Entity):
    number: str = ""
    delivered_to: Address = field(default_factory=Address)


class ResponseOrder(ResponseRecord):
    order: Order


class QueryOrder(Get[Order, ResponseOrder]):
    pass


class CommandQuote(DataTransferObject):
    delivered_to: Address
    attributes: JsonValue = None


class ResponseQuote(DataTransferObject):
    delivered_to: Address


def sales() -> UseFramework:
    """Orders, their read leaving what it answers to its DTO."""
    bus = UseFramework("sales", log_after_execution=False)
    bus.add_dependency("repository", MemoryRepository())

    @bus.feature(QueryOrder)
    @rest.get("/orders/{id}")
    @rpc()
    class OrderRead(EntityReads[Order]):
        pass

    return bus


def stock(declared: bool) -> UseFramework:
    """Goods that move: its read says what it answers, or leaves it to its DTO."""

    @dataclass(kw_only=True)
    class Move(Entity):
        warehouse: str = ""

    class ResponseMove(ResponseRecord):
        move: Move

    class QueryMove(Get[Move, ResponseMove]):
        pass

    bus = UseFramework("stock", log_after_execution=False)
    bus.add_dependency("repository", MemoryRepository())

    @bus.feature(QueryMove)
    @rest.get("/moves/{id}")
    @rpc()
    class MoveRead(EntityReads[Move]):
        if declared:

            def execute(self, dto: QueryMove) -> ResponseMove:
                return super().execute(dto)

    return bus


def accounting(declared: bool) -> UseFramework:
    """Entries of a journal, which accounting calls moves too."""

    @dataclass(kw_only=True)
    class Move(Entity):
        journal: str = ""

    class ResponseMove(ResponseRecord):
        move: Move

    class QueryMove(Get[Move, ResponseMove]):
        pass

    bus = UseFramework("accounting", log_after_execution=False)
    bus.add_dependency("repository", MemoryRepository())

    @bus.feature(QueryMove)
    @rest.get("/moves/{id}")
    @rpc()
    class MoveRead(EntityReads[Move]):
        if declared:

            def execute(self, dto: QueryMove) -> ResponseMove:
                return super().execute(dto)

    return bus


def accounts() -> UseFramework:
    """Who is signed in: a plain DTO named `Session`."""

    class Session(DataTransferObject):
        user: str

    class QueryCurrentSession(ReadOnly):
        pass

    class ResponseCurrentSession(DataTransferObject):
        session: Session

    bus = UseFramework("accounts", log_after_execution=False)

    @bus.feature(QueryCurrentSession)
    @rest.get("/session")
    @rpc()
    class CurrentSession(Feature):
        def execute(self, dto: QueryCurrentSession) -> ResponseCurrentSession:
            return ResponseCurrentSession(session=Session(user="ana"))

    return bus


def courses(planned: bool = False) -> UseFramework:
    """Courses and their days, each day a value object named `Session` a course holds."""

    @dataclass
    class Session:
        subject: str = ""

    @dataclass(kw_only=True)
    class Course(Entity):
        sessions: list[Session] = field(default_factory=list)

    class ResponseCourse(ResponseRecord):
        course: Course

    class QueryCourse(Get[Course, ResponseCourse]):
        pass

    class CommandPlanCourse(DataTransferObject):
        id: str
        sessions: list[Session]

    bus = UseFramework("courses", log_after_execution=False)
    bus.add_dependency("repository", MemoryRepository())

    @bus.feature(QueryCourse)
    @rest.get("/courses/{id}")
    @rpc()
    class CourseRead(EntityReads[Course]):
        pass

    if planned:

        @bus.feature(CommandPlanCourse)
        @rest.put("/courses/{id}")
        class PlanCourse(Feature):
            def execute(self, dto: CommandPlanCourse) -> None:
                return None

    return bus


def sale_and_lines() -> tuple[type, type]:
    """A sale, each of its lines what is sold."""

    @dataclass
    class Line:
        product: str = ""

    @dataclass(kw_only=True)
    class Sale(Entity):
        lines: list[Line] = field(default_factory=list)

    return Sale, Line


def delivery_and_lines() -> tuple[type, type]:
    """A delivery, each of its lines the lot it is taken from."""

    @dataclass
    class Line:
        lot: str = ""

    @dataclass(kw_only=True)
    class Delivery(Entity):
        lines: list[Line] = field(default_factory=list)

    return Delivery, Line


def _operation_of(document: Document, context: str, command: str) -> Document:
    """What the document says of the use case of `context` that answers `command`."""
    if "methods" in document:
        operations = document["methods"]
    else:
        operations = [one for item in document["paths"].values() for one in item.values()]
    return next(
        one
        for one in operations
        if one.get("x-sincpro-dto") == command
        and context in [tag if isinstance(tag, str) else tag["name"] for tag in one["tags"]]
    )


def _followed(document: Document, schema: Document, *path: str) -> Document:
    """What `schema` points at, once followed through the field of each step of `path`."""
    for step in (*path, None):
        while "$ref" in schema or "items" in schema:
            schema = schema.get("items") or (
                document["components"]["schemas"][schema["$ref"].rsplit("/", 1)[-1]]
            )
        if step is not None:
            schema = schema["properties"][step]
    return schema


def _fields_of(document: Document, schema: Document, *path: str) -> set[str]:
    """The fields of what `schema` points at."""
    return set(_followed(document, schema, *path)["properties"])


def _answer_of(operation: Document) -> Document:
    """The schema of what an operation answers."""
    if "result" in operation:
        return operation["result"]["schema"]
    return operation["responses"]["200"]["content"]["application/json"]["schema"]


@EVERY_DOCUMENT
@pytest.mark.parametrize("declared", [True, False], ids=["declared", "not declared"])
def test_two_entities_of_one_name_are_each_published_with_its_own_fields(
    document_of: Callable[[list[UseFramework]], Document], declared: bool
) -> None:
    document = document_of([stock(declared), accounting(declared)])

    for context, own, other in (
        ("stock", "warehouse", "journal"),
        ("accounting", "journal", "warehouse"),
    ):
        operation = _operation_of(document, context, "QueryMove")
        [entity] = operation.get("x-sincpro-entities") or [
            one["name"] for one in operation["tags"][1:]
        ]
        published = document["components"]["schemas"][entity]
        assert own in published["properties"] and other not in published["properties"]
        assert published["x-sincpro"]["entity"] == "Move"
        if declared:
            assert _followed(document, _answer_of(operation), "move") is published


@EVERY_DOCUMENT
def test_a_dto_is_never_described_by_a_value_object_of_another_context(
    document_of: Callable[[list[UseFramework]], Document],
) -> None:
    document = document_of([accounts(), courses()])

    signed_in = _answer_of(_operation_of(document, "accounts", "QueryCurrentSession"))
    assert _fields_of(document, signed_in, "session") == {"user"}
    course = {"$ref": "#/components/schemas/Course"}
    assert _fields_of(document, course, "sessions") == {"subject"}


@EVERY_DOCUMENT
def test_one_answer_describes_each_of_the_two_classes_of_one_name_it_holds(
    document_of: Callable[[list[UseFramework]], Document],
) -> None:
    Sale, SaleLine = sale_and_lines()
    Delivery, DeliveryLine = delivery_and_lines()

    class QueryShipped(ReadOnly):
        pass

    class ResponseShipped(DataTransferObject):
        sale: Sale
        delivery: Delivery
        returned: DeliveryLine
        refunded: SaleLine

    orders = UseFramework("orders", log_after_execution=False)

    @orders.feature(QueryShipped)
    @rest.get("/shipped")
    @rpc()
    class Shipped(Feature):
        def execute(self, dto: QueryShipped) -> ResponseShipped:
            raise NotImplementedError

    document = document_of([orders])
    answer = _answer_of(_operation_of(document, "orders", "QueryShipped"))

    assert _fields_of(document, answer, "sale", "lines") == {"product"}
    assert _fields_of(document, answer, "refunded") == {"product"}
    assert _fields_of(document, answer, "delivery", "lines") == {"lot"}
    assert _fields_of(document, answer, "returned") == {"lot"}


@EVERY_DOCUMENT
def test_two_classes_one_function_makes_are_told_apart_in_whatever_order_they_are_met(
    document_of: Callable[[list[UseFramework]], Document],
) -> None:
    """They share the module and the name, so pydantic numbers them in each answer: the first one
    of what was shipped is the second one of what came back."""
    SaleLine, DeliveryLine = (
        make_dataclass("Line", [(one, str, "")], module=__name__)
        for one in ("product", "lot")
    )
    orders = UseFramework("orders", log_after_execution=False)

    class QueryShipped(ReadOnly):
        pass

    class ResponseShipped(DataTransferObject):
        sold: SaleLine
        delivered: DeliveryLine

    class QueryReturned(ReadOnly):
        pass

    class ResponseReturned(DataTransferObject):
        delivered: DeliveryLine
        sold: SaleLine

    @orders.feature(QueryShipped)
    @rest.get("/shipped")
    @rpc()
    class Shipped(Feature):
        def execute(self, dto: QueryShipped) -> ResponseShipped:
            raise NotImplementedError

    @orders.feature(QueryReturned)
    @rest.get("/returned")
    @rpc()
    class Returned(Feature):
        def execute(self, dto: QueryReturned) -> ResponseReturned:
            raise NotImplementedError

    document = document_of([orders])

    for command in ("QueryShipped", "QueryReturned"):
        answer = _answer_of(_operation_of(document, "orders", command))
        assert _fields_of(document, answer, "sold") == {"product"}
        assert _fields_of(document, answer, "delivered") == {"lot"}


@EVERY_DOCUMENT
def test_a_list_never_takes_the_place_of_the_class_it_lists(
    document_of: Callable[[list[UseFramework]], Document],
) -> None:
    """`QueryItemsAnswer` is also what REST calls the list `QueryItems` answers."""

    class QueryItems(ReadOnly):
        pass

    class QueryItemsAnswer(DataTransferObject):
        product: str

    stock = UseFramework("stock", log_after_execution=False)

    @stock.feature(QueryItems)
    @rest.get("/items")
    @rpc()
    class Items(Feature):
        def execute(self, dto: QueryItems) -> list[QueryItemsAnswer]:
            return []

    document = document_of([stock])

    listed = document["components"]["schemas"]["QueryItemsAnswer"]
    assert set(listed.get("properties", ())) == {"product"}
    answer = _answer_of(_operation_of(document, "stock", "QueryItems"))
    assert _followed(document, answer) is listed


@EVERY_DOCUMENT
def test_a_class_named_like_one_of_the_framework_keeps_its_own_fields(
    document_of: Callable[[list[UseFramework]], Document],
) -> None:
    """The framework says how many records a collection holds in a `Count` of its own."""

    class Count(DataTransferObject):
        visits: int

    class QueryVisits(ReadOnly):
        pass

    class ResponseVisits(DataTransferObject):
        count: Count

    statistics = UseFramework("statistics", log_after_execution=False)

    @statistics.feature(QueryVisits)
    @rest.get("/visits")
    @rpc()
    class Visits(Feature):
        def execute(self, dto: QueryVisits) -> ResponseVisits:
            return ResponseVisits(count=Count(visits=0))

    @dataclass(kw_only=True)
    class Branch(Entity):
        orders: EntityCollection[Order] = field(default_factory=EntityCollection)

    class QueryBranch(Get[Branch, ResponseRecord]):
        pass

    company = UseFramework("company", log_after_execution=False)
    company.add_dependency("repository", MemoryRepository())

    @company.feature(QueryBranch)
    @rest.get("/branches/{id}")
    @rpc()
    class BranchRead(EntityReads[Branch]):
        pass

    document = document_of([statistics, company])

    visits = _answer_of(_operation_of(document, "statistics", "QueryVisits"))
    assert _fields_of(document, visits, "count") == {"visits"}
    branch = {"$ref": "#/components/schemas/Branch"}
    held = _fields_of(document, branch, "orders")
    assert held == {"items", "count", "cursor"}


def test_a_body_without_the_fields_of_its_path_points_at_the_class_it_is_sent() -> None:
    document = FastApiGateway([accounts(), courses(planned=True)]).app().openapi()

    planned = _operation_of(document, "courses", "CommandPlanCourse")["requestBody"]
    sent = planned["content"]["application/json"]["schema"]
    assert _fields_of(document, sent, "sessions") == {"subject"}


def test_a_route_the_project_writes_by_hand_keeps_its_own_class() -> None:
    """Its class is named like an entity of sales, whose route declares no answer."""

    app = FastAPI(separate_input_output_schemas=False)
    install_problem_handlers(app)

    @app.get("/queue", response_model=create_model("Order", position=(int, ...)))
    def queue() -> dict[str, int]:
        return {"position": 1}

    app.include_router(FastApiGateway([sales()]).router())
    document = app.openapi()

    assert _fields_of(document, _answer_of(document["paths"]["/queue"]["get"])) == {
        "position"
    }
    [entity] = _operation_of(document, "sales", "QueryOrder")["x-sincpro-entities"]
    assert "delivered_to" in document["components"]["schemas"][entity]["properties"]


def test_an_application_with_its_own_document_says_the_same_at_every_start() -> None:
    """Without the framework's handlers nothing lifts what the routes carry: it is read as it is,
    and a service that stores its document sees no change where there is none."""

    def started() -> Document:
        app = FastAPI()
        app.include_router(FastApiGateway([accounts(), courses()]).router())
        return app.openapi()

    assert started() == started()


@EVERY_DOCUMENT
def test_a_class_two_contexts_describe_in_two_ways_is_published_once(
    document_of: Callable[[list[UseFramework]], Document],
) -> None:
    freight = UseFramework("freight", log_after_execution=False)

    @freight.feature(CommandQuote)
    @rest.post("/quotes")
    @rpc()
    class Quote(Feature):
        def execute(self, dto: CommandQuote) -> ResponseQuote:
            return ResponseQuote(delivered_to=dto.delivered_to)

    published = document_of([sales(), freight])["components"]["schemas"]

    assert [one for one in published if "Address" in one] == ["Address"]
    assert [one for one in published if "JsonValue" in one] == ["JsonValue"]


@pytest.mark.parametrize(
    ("document_of", "envelope", "said"),
    [
        pytest.param(
            lambda bus: FastApiGateway([bus]).app().openapi(),
            "Problem",
            "status",
            id="FastAPI",
        ),
        pytest.param(lambda bus: RestGateway([bus]).openapi(), "Error", "error", id="REST"),
        pytest.param(
            lambda bus: RpcGateway([bus]).discover(), "ErrorData", "kind", id="JSON-RPC"
        ),
    ],
)
def test_an_entity_named_as_the_envelope_of_failures_leaves_it_as_it_is(
    document_of: Callable[[UseFramework], Document], envelope: str, said: str
) -> None:
    """A help desk has its own `Problem`: what a failed call answers is still described."""
    entity = make_dataclass(
        envelope, [("subject", str, "")], bases=(Entity,), kw_only=True, module=__name__
    )
    helpdesk = UseFramework("helpdesk", log_after_execution=False)
    helpdesk.add_dependency("repository", MemoryRepository())

    class QueryReported(Get[entity, ResponseRecord]):
        pass

    @helpdesk.feature(QueryReported)
    @rest.get("/reported/{id}")
    @rpc()
    class ReportedRead(EntityReads[entity]):
        pass

    published = document_of(helpdesk)["components"]["schemas"]

    assert said in published[envelope]["properties"]
    assert "subject" in published[f"helpdesk.{envelope}"]["properties"]
