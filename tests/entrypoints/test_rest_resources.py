"""A component served as a resource: one base the project writes, each operation's route from the
table of what it is for its entity — a record's reads and edits, its conversation, an interaction
—, a DTO that says its own route keeping it, a `ReadOnly` served on GET, and `routes` printing
what is served."""

import pytest
from pydantic import Field

from sincpro_framework import DataTransferObject, UseFramework
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.data_layer.orm import Repository
from sincpro_framework.entrypoints import rest
from sincpro_framework.entrypoints.entrypoint.route_table import routes, table
from sincpro_framework.interactions import Interaction, InteractionCommand, InteractionQuery
from sincpro_framework.plugins.conversations import EntityConversation
from sincpro_framework.sincpro_abstractions import Feature, ReadOnly
from tests.data_layer.orm.engines import fresh
from tests.plugins.conversations.shop import (
    CommandChangeOrderMessage,
    CommandEditOrderMessage,
    CommandFollowOrder,
    CommandPostOrderMessage,
    CommandReactToOrderMessage,
    CommandReadOrder,
    Order,
    QueryOrderMessageRevisions,
    QueryOrderTimeline,
    metadata,
)

pytest.importorskip("fastapi")

LUIS = {"baggage": "user_id=luis"}


def _served(gateway) -> list[tuple[str, str, str]]:
    return [(method, path, dto) for method, path, dto, *_ in routes(gateway)]


def test_a_conversation_is_served_under_its_record(tmp_path):
    from fastapi.testclient import TestClient

    from sincpro_framework.entrypoints import FastApiGateway

    repository = Repository(fresh(f"sqlite:///{tmp_path / 'shop.db'}", metadata))
    shop = UseFramework("shop", log_after_execution=False)
    shop.add_dependency("repository", repository)

    @shop.feature(
        [
            CommandPostOrderMessage,
            CommandEditOrderMessage,
            CommandChangeOrderMessage,
            CommandReactToOrderMessage,
            QueryOrderTimeline,
            QueryOrderMessageRevisions,
            CommandFollowOrder,
            CommandReadOrder,
        ]
    )
    @rest.resource("/orders")
    class OrderTalk(EntityConversation[Order]):
        pass

    api = FastApiGateway([shop])
    assert _served(api) == [
        ("PUT", "/shop/orders/{id}/following", "CommandFollowOrder"),
        ("GET", "/shop/orders/{id}/messages", "QueryOrderTimeline"),
        ("POST", "/shop/orders/{id}/messages", "CommandPostOrderMessage"),
        ("PATCH", "/shop/orders/{id}/messages/{message_id}", "CommandEditOrderMessage"),
        (
            "PUT",
            "/shop/orders/{id}/messages/{message_id}/reactions/{emoji}",
            "CommandReactToOrderMessage",
        ),
        (
            "GET",
            "/shop/orders/{id}/messages/{message_id}/revisions",
            "QueryOrderMessageRevisions",
        ),
        (
            "POST",
            "/shop/orders/{id}/messages/{message_id}/{action}",
            "CommandChangeOrderMessage",
        ),
        ("PUT", "/shop/orders/{id}/read", "CommandReadOrder"),
    ]

    order = Order(number="O-1")
    repository.save(order)
    http = TestClient(api.app())
    posted = http.post(
        f"/shop/orders/{order.id}/messages", json={"body": "Paid?"}, headers=LUIS
    )
    assert posted.status_code == 200, posted.text
    message_id = posted.json()["message"]["id"]

    pinned = http.post(f"/shop/orders/{order.id}/messages/{message_id}/pin", headers=LUIS)
    assert pinned.status_code == 200, pinned.text
    reacted = http.put(
        f"/shop/orders/{order.id}/messages/{message_id}/reactions/👍", json={}, headers=LUIS
    )
    assert reacted.status_code == 200, reacted.text

    page = http.get(f"/shop/orders/{order.id}/messages?include_events=false", headers=LUIS)
    assert page.status_code == 200, page.text
    (only,) = page.json()["entries"]
    assert (only["message"]["body"], only["message"]["pinned"]) == ("Paid?", True)


class CartState(DataTransferObject):
    status: str = "new"
    seats: list[str] = Field(default_factory=list)


class PickSeats(InteractionCommand):
    seats: list[str]


class QuoteSeats(InteractionQuery):
    pass


def test_an_interaction_is_a_resource_opened_read_and_moved_by_its_actions():
    from fastapi.testclient import TestClient

    from sincpro_framework.entrypoints import FastApiGateway

    sales = UseFramework("sales", log_after_execution=False)
    sales.store_context_in(InMemoryContexts())

    @sales.interaction
    @rest.resource("/tickets")
    class BuyTicket(Interaction[CartState]):
        @sales.interaction.operation
        def pick(self, dto: PickSeats) -> int:
            self.state.seats = list(dto.seats)
            return len(dto.seats)

        @sales.interaction.operation
        def quote(self, dto: QuoteSeats) -> int:
            return 10 * len(self.state.seats)

    api = FastApiGateway([sales])
    assert _served(api) == [
        ("GET", "/sales/tickets", "BuyTicketList"),
        ("POST", "/sales/tickets", "BuyTicketStart"),
        ("GET", "/sales/tickets/{id}", "BuyTicketRead"),
        ("POST", "/sales/tickets/{id}/pick", "PickSeats"),
        ("GET", "/sales/tickets/{id}/presence", "BuyTicketPresence"),
        ("PUT", "/sales/tickets/{id}/presence", "BuyTicketHeartbeat"),
        ("GET", "/sales/tickets/{id}/quote", "QuoteSeats"),
    ]

    http = TestClient(api.app())
    opened = http.post("/sales/tickets", json={}, headers=LUIS).json()
    picked = http.post(
        f"/sales/tickets/{opened['id']}/pick",
        json={"version": opened["version"], "seats": ["a1", "a2"]},
        headers=LUIS,
    )
    assert picked.json()["result"] == 2, picked.text
    read = http.get(f"/sales/tickets/{opened['id']}", headers=LUIS).json()
    assert (read["version"], read["state"]["seats"]) == (
        picked.json()["version"],
        ["a1", "a2"],
    )
    assert (
        http.get(f"/sales/tickets/{opened['id']}/quote", headers=LUIS).json()["result"] == 20
    )
    assert [
        one["id"] for one in http.get("/sales/tickets", headers=LUIS).json()["items"]
    ] == [opened["id"]]


def test_every_operation_of_an_interaction_is_a_method_of_its_base():
    """What a reader opens is what there is: the operations the base answers are methods of
    `Interaction`, a class's own replacing them."""
    for member in ("start", "read", "list", "heartbeat", "presence"):
        assert callable(getattr(Interaction, member)), member
        assert getattr(Interaction, member).__doc__, member

    sales = UseFramework("sales", log_after_execution=False)
    sales.store_context_in(InMemoryContexts())

    @sales.interaction
    class Checkout(Interaction[CartState]):
        @sales.interaction.operation
        def start(self, dto: PickSeats) -> int:
            self.state.seats = list(dto.seats)
            return len(dto.seats)

    with sales.context({"user_id": "luis"}):
        answered = sales(PickSeats(seats=["a1"]))
    assert answered is not None and answered.model_dump()["result"] == 1


class QueryOrderTotal(ReadOnly):
    id: str


class QueryOrderNote(ReadOnly):
    id: str


def test_a_readonly_is_a_get_and_a_route_a_dto_says_wins_over_the_resource():
    from sincpro_framework.entrypoints import FastApiGateway

    shop = UseFramework("shop", log_after_execution=False)

    @rest.get("/orders/{id}/total")
    class QueryOrderTotalRouted(QueryOrderTotal):
        pass

    @shop.feature([QueryOrderTotalRouted, QueryOrderNote])
    @rest.resource("/orders")
    class OrderFigures(Feature):
        def execute(self, dto):
            return None

    @shop.feature(QueryOrderTotal)
    @rest()
    class Plain(Feature):
        def execute(self, dto):
            return None

    api = FastApiGateway([shop])
    assert _served(api) == [
        ("GET", "/shop/order-total", "QueryOrderTotal"),
        ("GET", "/shop/orders/{id}/order-note", "QueryOrderNote"),
        ("GET", "/shop/orders/{id}/total", "QueryOrderTotalRouted"),
    ]

    api.route(QueryOrderNote, "GET /orders/{id}/note")
    assert ("GET", "/shop/orders/{id}/note", "QueryOrderNote") in _served(api)
    printed = table(routes(api))
    assert printed.splitlines()[0].split() == [
        "method",
        "path",
        "dto",
        "handler",
        "access",
        "role",
    ]
    assert "OrderFigures" in printed


def test_a_resource_speaks_the_project_language():
    """The table's fixed segments are the project's to rename; ids and actions stay."""
    from sincpro_framework.entrypoints import FastApiGateway

    shop = UseFramework("shop", log_after_execution=False)

    @shop.feature([QueryOrderTimeline, CommandChangeOrderMessage])
    @rest.resource("/pedidos", segments={"messages": "mensajes"})
    class Conversacion(EntityConversation[Order]):
        pass

    assert _served(FastApiGateway([shop])) == [
        ("GET", "/shop/pedidos/{id}/mensajes", "QueryOrderTimeline"),
        (
            "POST",
            "/shop/pedidos/{id}/mensajes/{message_id}/{action}",
            "CommandChangeOrderMessage",
        ),
    ]


def test_a_component_on_derived_paths_is_named_and_one_on_a_resource_is_not():
    from sincpro_framework.entrypoints import FastApiGateway

    shop = UseFramework("shop", log_after_execution=False)

    @shop.feature([QueryOrderTimeline, CommandPostOrderMessage])
    @rest()
    class Derived(EntityConversation[Order]):
        pass

    @shop.feature([QueryOrderMessageRevisions, CommandFollowOrder])
    @rest.resource("/orders")
    class AtOneBase(EntityConversation[Order]):
        pass

    (problem,) = FastApiGateway([shop]).find_problems()
    assert problem.startswith("shop.Derived answers 2 operations on paths derived")


def test_the_inbox_and_the_conversations_list_are_resources_of_the_caller():
    from sincpro_framework.entrypoints import FastApiGateway
    from sincpro_framework.plugins.conversations import ConversationListing, NotificationInbox
    from tests.plugins.conversations.test_conversations_sql import (
        CommandReadMyNotifications,
        QueryMyConversations,
        QueryMyInbox,
    )

    shop = UseFramework("shop", log_after_execution=False)

    @shop.feature([QueryMyInbox, CommandReadMyNotifications])
    @rest.resource("/inbox")
    class MyInbox(NotificationInbox):
        pass

    @shop.feature([QueryMyConversations])
    @rest.resource("/conversations")
    class MyConversations(ConversationListing):
        pass

    assert _served(FastApiGateway([shop])) == [
        ("GET", "/shop/conversations", "QueryMyConversations"),
        ("GET", "/shop/inbox", "QueryMyInbox"),
        ("PUT", "/shop/inbox/read", "CommandReadMyNotifications"),
    ]


def test_a_group_with_an_empty_prefix_serves_the_resource_at_its_base():
    """`/pedidos/pedidos/{id}` is the context's prefix over the resource's base: an empty prefix
    leaves the base alone."""
    from sincpro_framework.entrypoints import FastApiGateway

    pedidos = UseFramework("pedidos", log_after_execution=False)

    @pedidos.feature([QueryOrderTimeline])
    @rest.resource("/pedidos", segments={"messages": "mensajes"})
    class Conversacion(EntityConversation[Order]):
        pass

    api = FastApiGateway([pedidos]).group(pedidos, prefix="", version="v1")
    assert _served(api) == [("GET", "/v1/pedidos/{id}/mensajes", "QueryOrderTimeline")]
