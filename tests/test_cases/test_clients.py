"""One test case, every entrypoint it is published on: the same typed answer, the same caller and the
same refusal on the bus, over REST, JSON-RPC and MCP — in this process and at services already
running.

The incidents this guards: a test case proved on the bus while its REST route answered a 404
outside the problem shape (#368); local and running_clients answering differently (#456). A client that
answers differently from the bus fails here, naming its entrypoint.
"""

import asyncio
import socket
import threading
import time
from collections.abc import Iterator

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("fastmcp")
pytest.importorskip("httpx")

from sincpro_framework import FailureKind  # noqa: E402
from sincpro_framework.test_cases import exceptions  # noqa: E402
from sincpro_framework.test_cases import (  # noqa: E402
    BusClient,
    Client,
    McpClient,
    ProblemError,
    RestClient,
    RpcClient,
    clients,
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

COLLECTING = clients([payments], gateways(), sends=[CommandCollect])
READING_DUES = clients([payments], gateways(), sends=[QueryDues])


def test_a_test_case_runs_through_the_bus_and_every_gateway_that_publishes_what_it_sends():
    """Derived, never declared: MCP publishes `collect` but not `dues`, no wire publishes
    `reverse` — that one runs on the bus alone."""
    assert [str(client) for client in COLLECTING] == ["direct", "rest", "rpc", "mcp"]
    assert [str(client) for client in READING_DUES] == ["direct", "rest", "rpc"]
    assert [
        str(client) for client in clients([payments], gateways(), sends=[CommandReverse])
    ] == ["direct"]
    assert [
        str(client)
        for client in clients([payments], gateways(), sends=[CommandCollect, QueryDues])
    ] == ["direct", "rest", "rpc"]


def test_a_command_no_bus_answers_is_refused_before_the_test_case_runs():
    with pytest.raises(exceptions.ProgrammingError, match="CommandCollect"):
        clients([], gateways(), sends=[CommandCollect])


@pytest.mark.parametrize("client", COLLECTING, ids=str)
def test_every_client_answers_the_same_response_as_the_same_caller(client: Client):
    answer = client(CommandCollect(member_id="M-1", dues=2), ResponseCollect, COUNTER)

    assert answer == ResponseCollect(covered=2, by="user:counter")


@pytest.mark.parametrize("client", COLLECTING, ids=str)
def test_every_client_raises_the_same_problem(client: Client):
    """A rule of the business, a caller nobody signed in and one who may not: the kind is the
    same word on every wire, and what the caller reads too."""
    with pytest.raises(ProblemError) as raised:
        client(CommandCollect(member_id="M-1", dues=OWED + 1), ResponseCollect, COUNTER)
    assert raised.value.entrypoint is client.kind
    assert raised.value.problem.kind is FailureKind.DOMAIN
    assert raised.value.problem.detail == f"only {OWED} dues are owed"

    with pytest.raises(ProblemError) as raised:
        client(CommandCollect(member_id="M-1", dues=1), ResponseCollect)
    assert raised.value.problem.kind is FailureKind.UNAUTHENTICATED

    with pytest.raises(ProblemError) as raised:
        client(CommandCollect(member_id="M-1", dues=1), ResponseCollect, VISITOR)
    assert raised.value.problem.kind is FailureKind.PERMISSION_DENIED


@pytest.mark.parametrize("client", READING_DUES, ids=str)
def test_a_query_reads_the_same_through_the_url(client: Client):
    """`GET` carries the DTO in the URL: a field of the path escaped as a segment, a list in the
    query string as JSON — and the answer is the bus's."""
    answer = client(QueryDues(member_id="M 1-ñ", months=[1, 2]), ResponseDues, VISITOR)

    assert answer == ResponseDues(member_id="M 1-ñ", months=[1, 2])


def test_a_client_refuses_a_command_its_wire_does_not_publish():
    api, _, mcp = gateways()
    for client in (RestClient(api), McpClient(mcp)):
        with pytest.raises(exceptions.ProgrammingError, match="CommandReverse"):
            client(CommandReverse(receipt_id="R-1"), ResponseReverse, COUNTER)

    assert BusClient([payments])(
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


def test_clients_reach_a_service_already_running(running: str):
    """The same test case at a service running elsewhere: no bus client — its buses are not here —
    and every wire answers and refuses as it does in this process."""
    running_clients = clients([], gateways(), sends=[CommandCollect], base_url=running)
    assert [str(client) for client in running_clients] == ["rest", "rpc", "mcp"]

    for client in running_clients:
        answer = client(CommandCollect(member_id="M-1", dues=2), ResponseCollect, COUNTER)
        assert answer == ResponseCollect(covered=2, by="user:counter"), client
        with pytest.raises(ProblemError) as raised:
            client(CommandCollect(member_id="M-1", dues=OWED + 1), ResponseCollect, COUNTER)
        assert raised.value.problem.kind is FailureKind.DOMAIN, client


def _answering(status: int, body: str, media_type: str):
    """An app that answers every request with one status and body — a proxy's page, a service of
    another release."""
    from starlette.applications import Starlette
    from starlette.responses import Response
    from starlette.routing import Route

    return Starlette(
        routes=[
            Route(
                "/{path:path}",
                lambda request: Response(body, status, media_type=media_type),
                methods=["GET", "POST"],
            )
        ]
    )


def test_an_answer_that_is_no_problem_is_an_internal_problem_naming_it():
    """A proxy's HTML page, a JSON-RPC path that is wrong, a failure kind of a newer release: the
    test reads a `ProblemError` saying what came back, never a JSON decoding error."""
    api, rpc, _ = gateways()
    proxy_page = _answering(502, "<h1>502 Bad Gateway</h1>", "text/html")
    newer_release = _answering(
        409, '{"kind": "from_a_newer_release", "detail": "x"}', "application/json"
    )

    for client in (
        RestClient(api, app=proxy_page),
        RpcClient(rpc, path="/wrong"),
        RestClient(api, app=newer_release),
    ):
        with pytest.raises(ProblemError) as raised:
            client(CommandCollect(member_id="M-1", dues=1), ResponseCollect, COUNTER)
        assert raised.value.problem.kind is FailureKind.INTERNAL, client
        assert "not a problem" in (raised.value.problem.detail or ""), client


def test_an_mcp_client_runs_inside_an_async_test():
    """An async test already runs an event loop: the client's call runs beside it, as the same
    caller."""
    _, _, mcp = gateways()

    async def an_async_test():
        return McpClient(mcp)(
            CommandCollect(member_id="M-1", dues=2), ResponseCollect, COUNTER
        )

    assert asyncio.run(an_async_test()) == ResponseCollect(covered=2, by="user:counter")
