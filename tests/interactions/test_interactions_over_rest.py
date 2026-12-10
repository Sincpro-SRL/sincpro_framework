"""What a client sees of an interaction over REST: one route per operation, the envelope every
answer carries, a stale version as a conflict, and the answer schemas OpenAPI publishes."""

from typing import Any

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

        @sales.interaction.operation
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
        "topic",
    }
    assert opened["topic"].startswith("interaction:sales.BuyTicket:")
    assert opened["topic"].endswith(f":{opened['id']}")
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


def _notices(stream, wanted: int) -> list[dict]:
    """The first `wanted` notices of a stream of changes, then the stream left."""
    import json

    found: list[dict] = []
    for line in stream.iter_lines():
        if line.startswith("data: "):
            found.append(json.loads(line[len("data: ") :]))
            if len(found) == wanted:
                break
    return found


def test_a_screen_streams_an_interaction_and_reads_again_when_told():
    """`GET /changes?topic=` tells where the topic stands, then each version another client
    stores — opened by the caller's own read, so another owner's interaction is not found and
    a topic no read answers neither."""
    pytest.importorskip("fastapi")
    import threading
    import time
    from datetime import timedelta

    from fastapi.testclient import TestClient

    from sincpro_framework.entrypoints import RestGateway

    sales = UseFramework("sales", log_after_execution=False)
    sales.store_context_in(InMemoryContexts())

    @sales.interaction
    class BuyTicket(Interaction[CartState]):
        @sales.interaction.operation
        def pick(self, dto: PickSeats) -> int:
            self.state.seats = list(dto.seats)
            return len(dto.seats)

    gateway = RestGateway({"sales": sales}, changes_lasting=timedelta(milliseconds=600))
    http = TestClient(gateway.app())
    opened = http.post("/sales/buy-ticket-start", json={}, headers=ANA).json()

    def another_device() -> None:
        time.sleep(0.2)
        http.post(
            "/sales/pick-seats",
            json={"id": opened["id"], "version": opened["version"], "seats": ["a1"]},
            headers=ANA,
        )

    writer = threading.Thread(target=another_device)
    writer.start()
    with http.stream("GET", f"/changes?topic={opened['topic']}", headers=ANA) as stream:
        assert stream.headers["content-type"].startswith("text/event-stream")
        heard = _notices(stream, 2)
    writer.join()

    read = http.post("/sales/buy-ticket-read", json={"id": opened["id"]}, headers=ANA).json()
    assert heard == [
        {"topic": opened["topic"], "position": str(opened["version"])},
        {"topic": opened["topic"], "position": str(read["version"])},
    ]
    assert read["state"]["seats"] == ["a1"]
    refused = http.get(f"/changes?topic={opened['topic']}", headers=LUIS)
    assert refused.status_code == 404  # a status, not a stream: EventSource stops there
    assert refused.json()["error"]["kind"] == "not_found"
    assert http.get("/changes?topic=interaction:sales.Nothing:1").status_code == 404
    luis_named = http.post(
        "/sales/buy-ticket-start", json={"id": opened["id"]}, headers=LUIS
    ).json()
    assert luis_named["topic"] != opened["topic"]  # the same id, another owner: another topic
    assert http.get("/changes").status_code == 422


def test_the_document_publishes_the_topics_a_screen_may_stream():
    pytest.importorskip("starlette")
    from sincpro_framework.entrypoints import RestGateway

    sales = UseFramework("sales", log_after_execution=False)
    sales.store_context_in(InMemoryContexts())

    @sales.interaction
    class BuyTicket(Interaction[CartState]):
        pass

    paths = RestGateway({"sales": sales}).openapi()["paths"]
    streamed = paths["/changes"]["get"]

    assert streamed["x-sincpro-topics"] == [
        {
            "topic": "interaction:sales.BuyTicket:{key}",
            "read": streamed["x-sincpro-topics"][0]["read"],
        }
    ]
    assert "buy" in streamed["x-sincpro-topics"][0]["read"].lower()
    assert list(streamed["responses"]["200"]["content"]) == ["text/event-stream"]
    assert [one["name"] for one in streamed["parameters"]] == ["topic"]


def test_the_fastapi_wire_streams_the_same_topics():
    """`FastApiGateway.app()` serves `/changes` too — what a project on FastAPI streams —, each
    topic opened by its read on the bus as the caller, a refusal answered by the problem
    handlers."""
    pytest.importorskip("fastapi")
    import json
    from datetime import timedelta

    from fastapi.testclient import TestClient

    from sincpro_framework.entrypoints import FastApiGateway, Profile

    sales = UseFramework("sales", log_after_execution=False)
    sales.store_context_in(InMemoryContexts())

    @sales.interaction
    class BuyTicket(Interaction[CartState]):
        pass

    with sales.context({"user_id": "ana"}):
        opened: Any = sales(BuyTicket.Start())
    app = FastApiGateway({"sales": sales}, profile=Profile.RPC).app(
        changes_lasting=timedelta(milliseconds=200)
    )
    http = TestClient(app)

    with http.stream(
        "GET", "/changes", params={"topic": opened.topic}, headers=ANA
    ) as stream:
        told = [
            json.loads(line[len("data: ") :])
            for line in stream.iter_lines()
            if line.startswith("data: ")
        ]
    refused = http.get("/changes", params={"topic": opened.topic}, headers=LUIS)

    assert told == [{"topic": opened.topic, "position": str(opened.version)}]
    assert (refused.status_code, refused.json()["kind"]) == (404, "not_found")
