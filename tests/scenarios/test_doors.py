"""One scenario, every door it is published on: the same typed answer, the same caller and the
same refusal on the bus, over REST, JSON-RPC and MCP — in this process and at services already
running.

The incidents this guards: a scenario proved on the bus while its REST route answered a 404
outside the problem shape (#368); local and remote answering differently (#456). A door that
answers differently from the bus fails here, naming the door.
"""

import socket
import threading
import time
from collections.abc import Iterator

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("fastmcp")
pytest.importorskip("httpx")

from sincpro_framework import FailureKind  # noqa: E402
from sincpro_framework.scenarios import exceptions  # noqa: E402
from sincpro_framework.scenarios import (  # noqa: E402
    BusDoor,
    Door,
    McpDoor,
    Refused,
    RestDoor,
    doors,
)

from .payments import (  # noqa: E402
    COUNTER,
    OWED,
    VISITOR,
    CommandCollect,
    CommandReverse,
    QueryDues,
    ResponseCollect,
    ResponseDues,
    ResponseReverse,
    gateways,
    payments,
)

COLLECTING = doors([payments], gateways(), sends=[CommandCollect])
READING_DUES = doors([payments], gateways(), sends=[QueryDues])


def test_a_scenario_runs_through_the_bus_and_every_gateway_that_publishes_what_it_sends():
    """Derived, never declared: MCP publishes `collect` but not `dues`, no wire publishes
    `reverse` — that one runs on the bus alone."""
    assert [str(door) for door in COLLECTING] == ["bus", "rest", "rpc", "mcp"]
    assert [str(door) for door in READING_DUES] == ["bus", "rest", "rpc"]
    assert [str(door) for door in doors([payments], gateways(), sends=[CommandReverse])] == [
        "bus"
    ]
    assert [
        str(door) for door in doors([payments], gateways(), sends=[CommandCollect, QueryDues])
    ] == ["bus", "rest", "rpc"]


def test_a_command_no_bus_answers_is_refused_before_the_scenario_runs():
    with pytest.raises(exceptions.ProgrammingError, match="CommandCollect"):
        doors([], gateways(), sends=[CommandCollect])


@pytest.mark.parametrize("door", COLLECTING, ids=str)
def test_every_door_answers_the_same_response_as_the_same_caller(door: Door):
    answer = door(CommandCollect(member_id="M-1", dues=2), ResponseCollect, COUNTER)

    assert answer == ResponseCollect(covered=2, by="user:counter")


@pytest.mark.parametrize("door", COLLECTING, ids=str)
def test_every_door_refuses_with_the_same_problem(door: Door):
    """A rule of the business, a caller nobody signed in and one who may not: the kind is the
    same word on every wire, and what the caller reads too."""
    with pytest.raises(Refused) as refused:
        door(CommandCollect(member_id="M-1", dues=OWED + 1), ResponseCollect, COUNTER)
    assert refused.value.door is door.kind
    assert refused.value.problem.kind is FailureKind.DOMAIN
    assert refused.value.problem.detail == f"only {OWED} dues are owed"

    with pytest.raises(Refused) as refused:
        door(CommandCollect(member_id="M-1", dues=1), ResponseCollect)
    assert refused.value.problem.kind is FailureKind.UNAUTHENTICATED

    with pytest.raises(Refused) as refused:
        door(CommandCollect(member_id="M-1", dues=1), ResponseCollect, VISITOR)
    assert refused.value.problem.kind is FailureKind.PERMISSION_DENIED


@pytest.mark.parametrize("door", READING_DUES, ids=str)
def test_a_query_reads_the_same_through_the_url(door: Door):
    """`GET` carries the DTO in the URL: a field of the path escaped as a segment, a list in the
    query string as JSON — and the answer is the bus's."""
    answer = door(QueryDues(member_id="M 1-ñ", months=[1, 2]), ResponseDues, VISITOR)

    assert answer == ResponseDues(member_id="M 1-ñ", months=[1, 2])


def test_a_door_refuses_a_command_its_wire_does_not_publish():
    api, _, mcp = gateways()
    for door in (RestDoor(api), McpDoor(mcp)):
        with pytest.raises(exceptions.ProgrammingError, match="CommandReverse"):
            door(CommandReverse(receipt_id="R-1"), ResponseReverse, COUNTER)

    assert BusDoor([payments])(
        CommandReverse(receipt_id="R-1"), ResponseReverse, COUNTER
    ) == ResponseReverse(reversed="R-1")


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def running() -> Iterator[str]:
    """The payments service already running — REST, JSON-RPC at `/rpc` and MCP at `/mcp` on one
    port, as a deployment serves them; its base URL."""
    uvicorn = pytest.importorskip("uvicorn")
    from starlette.applications import Starlette
    from starlette.routing import Mount

    api, rpc, mcp = gateways()
    mcp_app = mcp.server().http_app(path="/mcp")
    app = Starlette(
        routes=[*rpc.routes(), *mcp_app.routes, Mount("/", app=api.app())],
        lifespan=mcp_app.lifespan,
    )
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_remote_doors_reach_services_already_running(running: str):
    """The same scenario at a service running elsewhere: no bus door — its buses are not here —
    and every wire answers and refuses as it does in this process."""
    remote = doors([], gateways(), sends=[CommandCollect], remote=running)
    assert [str(door) for door in remote] == ["rest-remote", "rpc-remote", "mcp-remote"]

    for door in remote:
        answer = door(CommandCollect(member_id="M-1", dues=2), ResponseCollect, COUNTER)
        assert answer == ResponseCollect(covered=2, by="user:counter"), door
        with pytest.raises(Refused) as refused:
            door(CommandCollect(member_id="M-1", dues=OWED + 1), ResponseCollect, COUNTER)
        assert refused.value.problem.kind is FailureKind.DOMAIN, door
