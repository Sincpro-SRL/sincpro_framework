"""What a client sees of an interaction over REST: one route per operation, the envelope every
answer carries, a stale version as a conflict, and the answer schemas OpenAPI publishes."""

import pytest
from pydantic import Field

from sincpro_framework import DataTransferObject, UseFramework
from sincpro_framework.context import InMemoryContexts
from sincpro_framework.interactions import Interaction, InteractionCommand

ANA = {"baggage": "user_id=ana"}
LUIS = {"baggage": "user_id=luis"}


class CartState(DataTransferObject):
    """What every device of the buyer shows."""

    status: str = "new"
    seats: list[str] = Field(default_factory=list)


class PickSeats(InteractionCommand):
    """Choose the seats."""

    seats: list[str]


def test_a_client_drives_an_interaction_over_rest():
    """Start, write with the version read, lose with an old one, see who is here, find from
    another device what was started, and open or join by a shared name — the calls a
    generated client makes, as plain HTTP."""
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from sincpro_framework.entrypoints import RestGateway

    sales = UseFramework("sales", log_after_execution=False)
    sales.store_context_in(InMemoryContexts())

    @sales.interaction
    class BuyTicket(Interaction[CartState]):
        transitions = {"new": {"pick"}, "picked": {"pick"}}

        def pick(self, dto: PickSeats) -> int:
            self.state.seats = list(dto.seats)
            self.state.status = "picked"
            return len(dto.seats)

    app = RestGateway({"sales": sales}).app()
    http = TestClient(app)

    opened = http.post("/sales/buy-ticket-start", json={}, headers=ANA).json()
    assert set(opened) == {
        "id",
        "version",
        "state",
        "result",
        "released",
        "expires_at",
        "allowed",
    }
    assert opened["state"] == {"status": "new", "seats": []}

    picked = http.post(
        "/sales/pick-seats",
        json={"id": opened["id"], "version": opened["version"], "seats": ["a1", "a2"]},
        headers=ANA,
    )
    assert picked.status_code == 200
    assert picked.json()["result"] == 2
    assert picked.json()["state"] == {"status": "picked", "seats": ["a1", "a2"]}

    stale = http.post(
        "/sales/pick-seats",
        json={"id": opened["id"], "version": opened["version"], "seats": ["b1"]},
        headers=ANA,
    )
    assert (stale.status_code, stale.json()["error"]["kind"]) == (409, "conflict")

    unversioned = http.post(
        "/sales/pick-seats", json={"id": opened["id"], "seats": ["b1"]}, headers=ANA
    )
    assert unversioned.status_code == 422
    assert "version" in str(unversioned.json())

    other = http.post("/sales/buy-ticket-read", json={"id": opened["id"]}, headers=LUIS)
    assert (other.status_code, other.json()["error"]["kind"]) == (404, "not_found")

    beat = http.post(
        "/sales/buy-ticket-heartbeat",
        json={"id": opened["id"], "client_id": "phone", "activity": "paying"},
        headers=ANA,
    )
    assert beat.json()["version"] == picked.json()["version"]
    here = http.post("/sales/buy-ticket-presence", json={"id": opened["id"]}, headers=ANA)
    assert [(one["client_id"], one["user"]) for one in here.json()["result"]] == [
        ("phone", "ana")
    ]

    desktop = http.post("/sales/buy-ticket-list", json={}, headers=ANA).json()
    assert [item["id"] for item in desktop["items"]] == [opened["id"]]
    assert http.post("/sales/buy-ticket-list", json={}, headers=LUIS).json() == {"items": []}

    named = http.post(
        "/sales/buy-ticket-start", json={"id": "family-trip"}, headers=ANA
    ).json()
    again = http.post(
        "/sales/buy-ticket-start", json={"id": "family-trip"}, headers=ANA
    ).json()
    assert named["id"] == again["id"] == "family-trip"
    assert again["version"] == named["version"]

    schemas = http.get("/openapi.json").json()["components"]["schemas"]
    assert {
        "BuyTicketPickAnswer",
        "BuyTicketStartAnswer",
        "BuyTicketPresenceAnswer",
        "BuyTicketListAnswer",
    } <= set(schemas)
