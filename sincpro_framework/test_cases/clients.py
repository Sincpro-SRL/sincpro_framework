"""Test clients: one test case sent through every entrypoint its use cases are published on — the
bus directly, REST, JSON-RPC and MCP — in this process, or at a service already running.

    CLIENTS = clients([payments], [api, mcp], sends=[CommandCollect])
    ->  [direct, rest, mcp]          REST and MCP only because both publish CommandCollect

    @pytest.mark.parametrize("client", CLIENTS, ids=str)
    def test_the_counter_collects_the_oldest_dues_first(client: Client):
        answer = client(CommandCollect(member_id="M-1", dues=2), ResponseCollect, counter)
        assert answer.covered == 2

Context: a test case proved on the bus alone says nothing of the wire a person or an agent
reaches it by — a 404 answered outside the problem shape (#368), a remote answer that differs
from the local one (#456). Each client goes through its wire for real, as a test client does in
Starlette or Django: REST and JSON-RPC through the gateway's ASGI app (method, path, query string,
JSON, status, headers) or a base URL, MCP through an MCP client of the gateway's server. Every
client acts as the same `credentials`, answers the same typed Response and raises the same
`ProblemError` — the RFC 9457 `Problem` every wire tells — so a test asserts once for all of them.
The libraries of each wire are imported when its client is first used: a project that only has
buses imports this module with none of them.
"""

import asyncio
import contextvars
import json
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import quote

from pydantic import TypeAdapter

from sincpro_framework.auth import Credentials, security
from sincpro_framework.common.failures import Problem, problem_of
from sincpro_framework.common.naming.registered_name import registered_name
from sincpro_framework.context import EntrypointKind
from sincpro_framework.entrypoints import (
    Gateway,
    McpGateway,
    Operation,
    RestGateway,
    RpcGateway,
)

# The query string's own rule — the one the server decodes by — so a client never disagrees with it.
from sincpro_framework.entrypoints.adapters.rest.routing import is_plain
from sincpro_framework.exceptions import FailureKind
from sincpro_framework.test_cases import exceptions
from sincpro_framework.use_bus import UseFramework

if TYPE_CHECKING:
    from sincpro_framework.entrypoints import FastApiGateway


class Client(Protocol):
    """What a test case sends its Commands through. `str(client)` — its entrypoint — names it in
    a test's id, so `pytest -k rest` runs a test case through REST only."""

    kind: EntrypointKind

    def publishes(self, command: type) -> bool:
        """Whether a Command reaches a use case through this client."""
        ...

    def __call__(
        self, dto: Any, response: Any = None, credentials: Credentials | None = None
    ) -> Any:
        """`dto` sent as whoever `credentials` say — the answer typed as `response` when given,
        `ProblemError` when the use case answered a failure."""
        ...


def answered_as(response: Any, answer: Any) -> Any:
    """What a wire answered, as the Response the test expects — as it came when it names none."""
    if response is None:
        return answer
    return TypeAdapter(response).validate_python(answer)


def told_problem(told: Mapping[str, Any]) -> Problem:
    """The `Problem` out of a failure as a wire told it — the members it carries over the kind's
    defaults, the rest as its extensions.

        told_problem({"kind": "conflict", "reason": "STALE", "detail": "written by someone else",
                      "status": 409, "instance": "/v1/invoices/F-1"})
        ->  Problem(kind=conflict, reason="STALE", detail="written by someone else",
                    extensions={"instance": "/v1/invoices/F-1"}, …)
        told_problem({"kind": "not_found", "message": "F-9 does not exist"})     # JSON-RPC
        ->  Problem(kind=not_found, detail="F-9 does not exist", …)

    Context: FastAPI tells the problem as the body, the catalog REST gateway under `error`, MCP
    as the tool's structured content and JSON-RPC as the error's `data`, where what the caller
    reads is `message`. An answer that is no problem at all — a route the wire did not know,
    answered as plain text, a kind a newer release added — is told as an internal failure naming
    what came back, so a test sees it instead of a parsing error.
    """
    if told.get("kind") not in {kind.value for kind in FailureKind}:
        told = {"kind": FailureKind.INTERNAL, "detail": f"not a problem: {dict(told)}"}
    members = set(Problem.model_fields) - {"extensions"}
    kind = FailureKind(told["kind"])
    default = Problem.for_kind(
        kind, told.get("reason"), told.get("detail", told.get("message"))
    )
    return Problem.model_validate(
        {
            **default.model_dump(),
            **{name: value for name, value in told.items() if name in members},
            "extensions": {
                name: value
                for name, value in told.items()
                if name not in members and name != "message"
            },
        }
    )


def reached_on(gateway: Gateway) -> dict[type, tuple[dict[str, Any], Operation]]:
    """Each Command a gateway with a declared surface publishes → how a client reaches it
    (`addresses`) and its operation.

        reached_on(McpGateway([payments]))
        ->  {CommandCollect: ({"tool": "collect"}, <Operation payments.CommandCollect>)}
    """
    addresses = gateway.addresses()
    return {
        resolved.operation.command: (
            addresses[
                registered_name(resolved.operation.command, resolved.operation.bus.name)
            ],
            resolved.operation,
        )
        for resolved in gateway.surface()
    }


def http_client(app: Any, base_url: str | None) -> Any:
    """The HTTP client a test client sends through: the service at `base_url`, or `app` in this
    process — both `httpx.Client`, so one request is built for either.

    Context: Starlette's test client answers a crash as the 500 a real client receives, never
    raising it into the test; the server logged it.
    """
    try:
        if base_url is not None:
            import httpx  # pyright: ignore[reportMissingImports]

            return httpx.Client(base_url=base_url, timeout=30)
        from starlette.testclient import TestClient  # pyright: ignore[reportMissingImports]
    except ImportError as error:
        raise ImportError(
            "An HTTP test client needs httpx, and in this process Starlette's test client: "
            "pip install 'sincpro-framework[fastapi]' httpx"
        ) from error
    return TestClient(app, raise_server_exceptions=False)


def json_object_of(answer: Any) -> dict[str, Any]:
    """The JSON object an HTTP answer carries — or its status and the start of its text when it
    carries none: a proxy's HTML page, the 404 of a path that is wrong.

        json_object_of(<502 "<h1>Bad Gateway</h1>">)  ->  {"status": 502, "text": "<h1>Bad Gateway</h1>"}
    """
    try:
        body = answer.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        return body
    return {"status": answer.status_code, "text": answer.text[:500]}


@dataclass(frozen=True)
class RestAddress:
    """Where a client sends one Command over REST, and the schema of what it sends."""

    method: str
    path: str
    path_fields: tuple[str, ...]
    schema: Mapping[str, Any]


def rest_addresses(gateway: "FastApiGateway | RestGateway") -> dict[type, RestAddress]:
    """Each Command a REST gateway publishes → where a client sends it.

    Context: `FastApiGateway` declares its surface, so its addresses say it; the catalog
    `RestGateway` names no wire, and its route table does — a `Query` it serves on `GET` and on
    `POST` is sent as `GET`, as a client reading it would.
    """
    if isinstance(gateway, RestGateway):
        return {
            route.operation.dto: RestAddress(
                "GET" if "GET" in route.methods else route.methods[0],
                route.path,
                route.path_parameters,
                route.operation.json_schema,
            )
            for route in gateway.rest_routes()
        }
    return {
        command: RestAddress(
            reached["method"],
            reached["path"],
            tuple(reached["path_fields"]),
            operation.json_schema,
        )
        for command, (reached, operation) in reached_on(gateway).items()
    }


class BusClient:
    """A test case straight on the buses — no wire, as a Feature calling another context does.

    BusClient([payments, members])(CommandCollect(...), ResponseCollect, counter)
    """

    kind = EntrypointKind.DIRECT

    def __init__(self, buses: Sequence[UseFramework]):
        self._buses = tuple(buses)

    def publishes(self, command: type) -> bool:
        """Whether one of the buses answers `command`."""
        return any(bus.handler_of(command) is not None for bus in self._buses)

    def __call__(
        self, dto: Any, response: Any = None, credentials: Credentials | None = None
    ) -> Any:
        """`dto` on the bus that answers it, as whoever `credentials` say — authenticated by its
        `AccessControl`, as every wire does; a failure, authenticating included, is a
        `ProblemError` with its `Problem`, the error that raised it as its cause."""
        bus = next(
            (one for one in self._buses if one.handler_of(type(dto)) is not None), None
        )
        if bus is None:
            names = ", ".join(one.name for one in self._buses)
            raise exceptions.ProgrammingError(
                f"{type(dto).__name__} is answered by none of the buses of this client ({names})"
            )
        try:
            with security.authenticated_as(bus, credentials):
                return bus(dto, response)
        except Exception as error:
            problem = problem_of(error)
            raise exceptions.ProblemError(self.kind, problem, problem.body()) from error

    def __str__(self) -> str:
        return str(self.kind)


class RestClient:
    """A test case over REST — `FastApiGateway` or the catalog `RestGateway`, through its app in
    this process or the service at `base_url`.

        RestClient(api)                                      # the gateway's own app
        RestClient(api, app=app)                             # the project's app, its middleware too
        RestClient(api, base_url="https://staging.acme.bo")  # a service already running

    Context: the request a client builds from the gateway's addresses. `GET` and `DELETE` carry
    the DTO in the query string, a field that is not plain as JSON; any other method carries it
    as a JSON body. The path's fields go into the path. The credentials' headers go as they are.
    """

    kind = EntrypointKind.REST

    def __init__(
        self,
        gateway: "FastApiGateway | RestGateway",
        app: Any = None,
        base_url: str | None = None,
    ):
        self._gateway = gateway
        self._app = app
        self.base_url = base_url
        self._addresses: dict[type, RestAddress] | None = None
        self._http: Any = None

    def _addresses_now(self) -> dict[type, RestAddress]:
        if self._addresses is None:
            self._addresses = rest_addresses(self._gateway)
        return self._addresses

    def publishes(self, command: type) -> bool:
        """Whether the gateway serves a route for `command`."""
        return command in self._addresses_now()

    def _http_now(self) -> Any:
        if self._http is None:
            app = self._app
            if app is None and self.base_url is None:
                app = self._gateway.app()
            self._http = http_client(app, self.base_url)
        return self._http

    def _sent(self, address: RestAddress, dto: Any, headers: Mapping[str, str]) -> Any:
        """The request for `dto` at `address`, sent.

        1. The path's fields, out of the payload, into the path — each escaped as a segment.
        2. `GET` and `DELETE`: the rest in the query string — a plain field as itself, any other
           as JSON, as the wire decodes it (`payload_from_query`); `None` not sent.
        Final: any other method, the rest as a JSON body.
        """
        payload = TypeAdapter(type(dto)).dump_python(dto, mode="json")
        path = address.path
        for name in address.path_fields:
            path = path.replace(f"{{{name}}}", quote(str(payload.pop(name)), safe=""))
        if address.method not in ("GET", "DELETE"):
            return self._http_now().request(
                address.method, path, json=payload, headers=dict(headers)
            )
        properties = address.schema.get("properties") or {}
        query = {
            name: (
                value
                if isinstance(value, str)
                and is_plain(properties.get(name, {}), address.schema.get("$defs"))
                else json.dumps(value)
            )
            for name, value in payload.items()
            if value is not None
        }
        return self._http_now().request(
            address.method, path, params=query, headers=dict(headers)
        )

    def __call__(
        self, dto: Any, response: Any = None, credentials: Credentials | None = None
    ) -> Any:
        """`dto` over REST as whoever `credentials` say.

        1. Where the gateway serves it — refused when it serves no route for it.
        2. The request (`_sent`), with the credentials' headers.
        Final: a 2xx answered as `response`; any other a `ProblemError` with the problem the
        body tells, under `error` or as the body itself.
        """
        address = self._addresses_now().get(type(dto))
        if address is None:
            raise exceptions.ProgrammingError(
                f"{type(dto).__name__} has no REST route on this gateway: send it through a "
                "client whose gateway publishes it"
            )
        answer = self._sent(address, dto, credentials.headers if credentials else {})
        if answer.is_success:
            return answered_as(response, answer.json() if answer.content else None)
        body = json_object_of(answer)
        told = body["error"] if isinstance(body.get("error"), dict) else body
        raise exceptions.ProblemError(self.kind, told_problem(told), told)

    def __str__(self) -> str:
        return str(self.kind)


class RpcClient:
    """A test case over JSON-RPC 2.0 — the gateway's app in this process, or the service at
    `base_url`, at `path`.

        RpcClient(rpc)
        RpcClient(rpc, base_url="https://staging.acme.bo")
    """

    kind = EntrypointKind.RPC

    def __init__(
        self,
        gateway: RpcGateway,
        app: Any = None,
        base_url: str | None = None,
        path: str = "/rpc",
    ):
        self._gateway = gateway
        self._app = app
        self.base_url = base_url
        self._path = path
        self._methods: dict[type, str] | None = None
        self._http: Any = None
        self._sent_count = 0

    def _methods_now(self) -> dict[type, str]:
        if self._methods is None:
            self._methods = {
                command: reached["method"]
                for command, (reached, _) in reached_on(self._gateway).items()
            }
        return self._methods

    def publishes(self, command: type) -> bool:
        """Whether the gateway publishes a method for `command`."""
        return command in self._methods_now()

    def _http_now(self) -> Any:
        if self._http is None:
            app = self._app
            if app is None and self.base_url is None:
                app = self._gateway.app()
            self._http = http_client(app, self.base_url)
        return self._http

    def __call__(
        self, dto: Any, response: Any = None, credentials: Credentials | None = None
    ) -> Any:
        """`dto` as one JSON-RPC request, as whoever `credentials` say.

        1. The method the gateway publishes it as — refused when it publishes none.
        2. One request, its id counted per client, the credentials' headers with it.
        Final: its `result` answered as `response`; an `error` a `ProblemError` with the problem
        its `data` tells — any other answer, a `ProblemError` naming what came back.
        """
        method = self._methods_now().get(type(dto))
        if method is None:
            raise exceptions.ProgrammingError(
                f"{type(dto).__name__} has no JSON-RPC method on this gateway: send it through a "
                "client whose gateway publishes it"
            )
        self._sent_count += 1
        request = {
            "jsonrpc": "2.0",
            "id": self._sent_count,
            "method": method,
            "params": TypeAdapter(type(dto)).dump_python(dto, mode="json"),
        }
        headers = credentials.headers if credentials else {}
        answer = self._http_now().post(self._path, json=request, headers=dict(headers))
        body = json_object_of(answer)
        if answer.is_success and "result" in body:
            return answered_as(response, body["result"])
        error = body.get("error")
        told = (error.get("data") or error) if isinstance(error, dict) else body
        raise exceptions.ProblemError(self.kind, told_problem(told), told)

    def __str__(self) -> str:
        return str(self.kind)


def run_to_completion(coroutine: Any) -> Any:
    """The coroutine run to its result — on this thread, or beside an event loop already running
    here (an async test), on a thread of its own with this context: the identity the call acts
    as travels with it.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    with ThreadPoolExecutor(max_workers=1) as beside:
        return beside.submit(contextvars.copy_context().run, asyncio.run, coroutine).result()


class McpClient:
    """A test case over MCP — an MCP client of the gateway's server in this process, or of the
    server at `url`.

        McpClient(mcp)
        McpClient(mcp, url="https://staging.acme.bo/mcp")

    Context: in this process the client talks to the server in memory, as over stdio: there is
    no HTTP request, so the call acts as whoever `credentials` authenticate on the tool's bus —
    what the process opened, as a stdio server does. At `url` the credentials' headers go with
    the request, and the server authenticates them as it does any caller's.
    """

    kind = EntrypointKind.MCP

    def __init__(self, gateway: McpGateway, url: str | None = None):
        self._gateway = gateway
        self.url = url
        self._tools: dict[type, tuple[str, Operation]] | None = None
        self._server: Any = None

    def _tools_now(self) -> dict[type, tuple[str, Operation]]:
        if self._tools is None:
            self._tools = {
                command: (reached["tool"], operation)
                for command, (reached, operation) in reached_on(self._gateway).items()
            }
        return self._tools

    def publishes(self, command: type) -> bool:
        """Whether the gateway publishes a tool for `command`."""
        return command in self._tools_now()

    def _target(self, credentials: Credentials | None) -> Any:
        """What the MCP client connects to: the server at `url`, with the credentials' headers,
        or the gateway's server in memory, built once."""
        try:
            from fastmcp.client.transports import (  # pyright: ignore[reportMissingImports]
                StreamableHttpTransport,
            )
        except ImportError as error:
            raise ImportError(
                "An MCP test client needs FastMCP: pip install 'sincpro-framework[mcp]'"
            ) from error
        if self.url is not None:
            return StreamableHttpTransport(
                self.url, headers=dict(credentials.headers) if credentials else None
            )
        if self._server is None:
            self._server = self._gateway.server()
        return self._server

    async def _called(self, target: Any, tool: str, arguments: dict[str, Any]) -> Any:
        """One tool call on a session opened for it — its result, an error included."""
        import fastmcp  # pyright: ignore[reportMissingImports]

        async with fastmcp.Client(target) as session:
            return await session.call_tool(tool, arguments, raise_on_error=False)

    def __call__(
        self, dto: Any, response: Any = None, credentials: Credentials | None = None
    ) -> Any:
        """`dto` as one tool call, as whoever `credentials` say.

        1. The tool the gateway publishes it as — refused when it publishes none.
        2. In this process, the call inside the identity `credentials` authenticate on the
           tool's bus — a failure to authenticate a `ProblemError`, as every client raises it;
           at `url`, the credentials as the request's headers.
        Final: the tool's structured content answered as `response`; a tool error a
        `ProblemError` with the problem it carries.
        """
        found = self._tools_now().get(type(dto))
        if found is None:
            raise exceptions.ProgrammingError(
                f"{type(dto).__name__} has no MCP tool on this gateway: send it through a "
                "client whose gateway publishes it"
            )
        tool, operation = found
        target = self._target(credentials)
        with ExitStack() as acting:
            if self.url is None:
                try:
                    acting.enter_context(
                        security.authenticated_as(operation.bus, credentials)
                    )
                except Exception as error:
                    problem = problem_of(error)
                    raise exceptions.ProblemError(
                        self.kind, problem, problem.body()
                    ) from error
            arguments = TypeAdapter(type(dto)).dump_python(dto, mode="json")
            result = run_to_completion(self._called(target, tool, arguments))
        told = result.structured_content or {}
        if result.is_error:
            if "kind" not in told:
                told = {"text": " ".join(getattr(one, "text", "") for one in result.content)}
            raise exceptions.ProblemError(self.kind, told_problem(told), told)
        return answered_as(response, told)

    def __str__(self) -> str:
        return str(self.kind)


def client_of(gateway: Gateway, base_url: str | None) -> Client:
    """The test client of a gateway's wire — at `base_url` when given, in this process otherwise.

    Context: FastAPI is imported only for a gateway whose wire is REST and that is not the
    catalog's — one that is a `FastApiGateway` already loaded it. A wire with no test client yet
    (gRPC, a queue) is refused, naming it.
    """
    if isinstance(gateway, RestGateway):
        return RestClient(gateway, base_url=base_url)
    if isinstance(gateway, RpcGateway):
        return RpcClient(gateway, base_url=base_url)
    if isinstance(gateway, McpGateway):
        return McpClient(gateway, url=f"{base_url.rstrip('/')}/mcp" if base_url else None)
    if gateway.wire_name == "rest":
        from sincpro_framework.entrypoints import FastApiGateway

        if isinstance(gateway, FastApiGateway):
            return RestClient(gateway, base_url=base_url)
    raise exceptions.ProgrammingError(
        f"{type(gateway).__name__} ({gateway.wire_name}) has no test client yet: a test case "
        "reaches REST, JSON-RPC and MCP — send it through the bus"
    )


def clients(
    buses: Sequence[UseFramework],
    gateways: Sequence[Gateway | Client] = (),
    sends: Sequence[type] = (),
    base_url: str | None = None,
) -> list[Client]:
    """The test clients a test case runs through — the bus directly, and each gateway that
    publishes every Command it sends.

        clients([payments], [api, rpc, mcp], sends=[CommandCollect])
        ->  [direct, rest, rpc, mcp]
        clients([payments], [api, mcp], sends=[CommandCollect, CommandReverse])
        ->  [direct, rest]                MCP does not publish CommandReverse
        clients([payments], [RestClient(api, app=app)], sends=[CommandCollect])
        ->  [direct, rest]                through the project's own app
        clients([], [api, mcp], sends=[CommandCollect], base_url="https://staging.acme.bo")
        ->  [rest, mcp]                   the service runs elsewhere: no bus here; MCP at /mcp

    1. The bus client — unless the test case runs at a service elsewhere (`base_url`); a Command
       none of `buses` answers is refused: the test would fail on its first step.
    2. A client for each gateway (`client_of`), at `base_url` when given; a client given as it
       is is kept — the project's own app, its own URL.
    Final: the clients that publish every Command of `sends` — a use case published nowhere runs
    on the bus alone.
    """
    found: list[Client] = []
    if base_url is None:
        direct = BusClient(buses)
        unanswered = [command.__name__ for command in sends if not direct.publishes(command)]
        if unanswered:
            names = ", ".join(bus.name for bus in buses)
            raise exceptions.ProgrammingError(
                f"{', '.join(unanswered)}: answered by none of the buses ({names})"
            )
        found.append(direct)
    for one in gateways:
        client = client_of(one, base_url) if isinstance(one, Gateway) else one
        if all(client.publishes(command) for command in sends):
            found.append(client)
    return found
