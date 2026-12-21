"""Doors: one scenario sent through every surface its use cases are published on — the bus, REST,
JSON-RPC and MCP, in this process or at services already running.

    DOORS = doors([payments], [api, mcp], sends=[CommandCollect])
    ->  [bus, rest, mcp]          REST and MCP only because both publish CommandCollect

    @pytest.mark.parametrize("door", DOORS, ids=str)
    def test_the_counter_collects_the_oldest_dues_first(door: Door):
        answer = door(CommandCollect(member_id="M-1", dues=2), ResponseCollect, counter)
        assert answer.covered == 2

Context: a scenario proved on the bus alone says nothing of the wire a person or an agent reaches
it by — a 404 answered outside the problem shape (#368), a remote answer that differs from the
local one (#456). Each door goes through its wire for real: REST and JSON-RPC through the
gateway's ASGI app (method, path, query string, JSON, status, headers) or a base URL, MCP through
an MCP client of the gateway's server. Every door acts as the same `credentials`, answers the same
typed Response and refuses with the same `Refused` — the `Problem` every wire tells — so a test
asserts once for all of them. The libraries of each wire are imported when its door is first
used: a project that only has buses imports this module with none of them.
"""

import asyncio
import json
from collections.abc import Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import quote

from pydantic import TypeAdapter

from sincpro_framework.auth import Credentials, security
from sincpro_framework.common.failures import Problem, problem_of
from sincpro_framework.common.naming.registered_name import registered_name
from sincpro_framework.entrypoints import (
    Gateway,
    McpGateway,
    Operation,
    RestGateway,
    RpcGateway,
)

# The query string's own rule — the one the server decodes by — so a door never disagrees with it.
from sincpro_framework.entrypoints.adapters.rest.routing import is_plain
from sincpro_framework.exceptions import FailureKind
from sincpro_framework.scenarios import exceptions
from sincpro_framework.use_bus import UseFramework

if TYPE_CHECKING:
    from sincpro_framework.entrypoints import FastApiGateway


class DoorKind(StrEnum):
    """The surface a door reaches a use case by — what `pytest --door` selects."""

    BUS = "bus"
    REST = "rest"
    RPC = "rpc"
    MCP = "mcp"


class Door(Protocol):
    """What a scenario sends its Commands through. `str(door)` names it in a test's id."""

    kind: DoorKind

    @property
    def remote(self) -> bool:
        """Whether the door reaches services running elsewhere, not this process."""
        ...

    def publishes(self, command: type) -> bool:
        """Whether a Command reaches a use case through this door."""
        ...

    def __call__(
        self, dto: Any, response: Any = None, credentials: Credentials | None = None
    ) -> Any:
        """`dto` sent through the door as whoever `credentials` say — the answer typed as
        `response` when given, `Refused` when the use case answered a failure."""
        ...


def answered_as(response: Any, answer: Any) -> Any:
    """What a wire answered, as the Response the scenario expects — as it came when it names
    none."""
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
    answered as plain text — is told as an internal failure naming it, so a scenario sees it.
    """
    if "kind" not in told:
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
    """The HTTP client a door sends through: the service at `base_url`, or `app` in this
    process — both `httpx.Client`, so a door builds one request for either.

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
            "An HTTP door needs httpx, and in this process Starlette's test client: "
            "pip install 'sincpro-framework[fastapi]' httpx"
        ) from error
    return TestClient(app, raise_server_exceptions=False)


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


class BusDoor:
    """A scenario straight on the buses — no wire, as a Feature calling another context does.

    BusDoor([payments, members])(CommandCollect(...), ResponseCollect, counter)
    """

    kind = DoorKind.BUS
    remote = False

    def __init__(self, buses: Sequence[UseFramework]):
        self._buses = tuple(buses)

    def publishes(self, command: type) -> bool:
        """Whether one of the buses answers `command`."""
        return any(bus.handler_of(command) is not None for bus in self._buses)

    def __call__(
        self, dto: Any, response: Any = None, credentials: Credentials | None = None
    ) -> Any:
        """`dto` on the bus that answers it, as whoever `credentials` say — authenticated by its
        `AccessControl`, as every wire does; a failure, authenticating included, is `Refused`
        with its `Problem`, the error that raised it as its cause."""
        bus = next(
            (one for one in self._buses if one.handler_of(type(dto)) is not None), None
        )
        if bus is None:
            names = ", ".join(one.name for one in self._buses)
            raise exceptions.ProgrammingError(
                f"{type(dto).__name__} is answered by none of the buses of this door ({names})"
            )
        try:
            with security.authenticated_as(bus, credentials):
                return bus(dto, response)
        except Exception as error:
            problem = problem_of(error)
            raise exceptions.Refused(self.kind, problem, problem.body()) from error

    def __str__(self) -> str:
        return str(self.kind)


class RestDoor:
    """A scenario over REST — `FastApiGateway` or the catalog `RestGateway`, through its app in
    this process or the service at `base_url`.

        RestDoor(api)                                      # the gateway's own app
        RestDoor(api, app=app)                             # the project's app, its middleware too
        RestDoor(api, base_url="https://staging.acme.bo")  # a service already running

    Context: the request a client builds from the gateway's addresses. `GET` and `DELETE` carry
    the DTO in the query string, a field that is not plain as JSON; any other method carries it
    as a JSON body. The path's fields go into the path. The credentials' headers go as they are.
    """

    kind = DoorKind.REST

    def __init__(
        self,
        gateway: "FastApiGateway | RestGateway",
        app: Any = None,
        base_url: str | None = None,
    ):
        self._gateway = gateway
        self._app = app
        self._base_url = base_url
        self._addresses: dict[type, RestAddress] | None = None
        self._client: Any = None

    @property
    def remote(self) -> bool:
        return self._base_url is not None

    def _addresses_now(self) -> dict[type, RestAddress]:
        if self._addresses is None:
            self._addresses = rest_addresses(self._gateway)
        return self._addresses

    def publishes(self, command: type) -> bool:
        """Whether the gateway serves a route for `command`."""
        return command in self._addresses_now()

    def _client_now(self) -> Any:
        if self._client is None:
            app = self._app if self._app is not None or self.remote else self._gateway.app()
            self._client = http_client(app, self._base_url)
        return self._client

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
            return self._client_now().request(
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
        return self._client_now().request(
            address.method, path, params=query, headers=dict(headers)
        )

    def __call__(
        self, dto: Any, response: Any = None, credentials: Credentials | None = None
    ) -> Any:
        """`dto` over REST as whoever `credentials` say.

        1. Where the gateway serves it — refused when it serves no route for it.
        2. The request (`_sent`), with the credentials' headers.
        Final: a 2xx answered as `response`; any other `Refused` with the problem the body
        tells, under `error` or as the body itself.
        """
        address = self._addresses_now().get(type(dto))
        if address is None:
            raise exceptions.ProgrammingError(
                f"{type(dto).__name__} has no REST route on this gateway: send it through a door "
                "that publishes it"
            )
        answer = self._sent(address, dto, credentials.headers if credentials else {})
        body = answer.json() if answer.content else None
        if answer.is_success:
            return answered_as(response, body)
        if not isinstance(body, dict):
            body = {"status": answer.status_code, "text": answer.text[:500]}
        told = body["error"] if isinstance(body.get("error"), dict) else body
        raise exceptions.Refused(self.kind, told_problem(told), told)

    def __str__(self) -> str:
        return f"{self.kind}-remote" if self.remote else str(self.kind)


class RpcDoor:
    """A scenario over JSON-RPC 2.0 — the gateway's app in this process, or the service at
    `base_url`, at `path`.

        RpcDoor(rpc)
        RpcDoor(rpc, base_url="https://staging.acme.bo")
    """

    kind = DoorKind.RPC

    def __init__(
        self,
        gateway: RpcGateway,
        app: Any = None,
        base_url: str | None = None,
        path: str = "/rpc",
    ):
        self._gateway = gateway
        self._app = app
        self._base_url = base_url
        self._path = path
        self._methods: dict[type, str] | None = None
        self._client: Any = None
        self._sent_count = 0

    @property
    def remote(self) -> bool:
        return self._base_url is not None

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

    def _client_now(self) -> Any:
        if self._client is None:
            app = self._app if self._app is not None or self.remote else self._gateway.app()
            self._client = http_client(app, self._base_url)
        return self._client

    def __call__(
        self, dto: Any, response: Any = None, credentials: Credentials | None = None
    ) -> Any:
        """`dto` as one JSON-RPC request, as whoever `credentials` say.

        1. The method the gateway publishes it as — refused when it publishes none.
        2. One request, its id counted per door, the credentials' headers with it.
        Final: its `result` answered as `response`; an `error` `Refused` with the problem its
        `data` tells.
        """
        method = self._methods_now().get(type(dto))
        if method is None:
            raise exceptions.ProgrammingError(
                f"{type(dto).__name__} has no JSON-RPC method on this gateway: send it through a "
                "door that publishes it"
            )
        self._sent_count += 1
        request = {
            "jsonrpc": "2.0",
            "id": self._sent_count,
            "method": method,
            "params": TypeAdapter(type(dto)).dump_python(dto, mode="json"),
        }
        headers = credentials.headers if credentials else {}
        answer = self._client_now().post(self._path, json=request, headers=dict(headers))
        body = answer.json() if answer.content else {}
        if "error" not in body and answer.is_success:
            return answered_as(response, body.get("result"))
        error = body.get("error") or {"data": {"status": answer.status_code}}
        told = error.get("data") or {}
        raise exceptions.Refused(self.kind, told_problem(told), told)

    def __str__(self) -> str:
        return f"{self.kind}-remote" if self.remote else str(self.kind)


class McpDoor:
    """A scenario over MCP — an MCP client of the gateway's server in this process, or of the
    server at `url`.

        McpDoor(mcp)
        McpDoor(mcp, url="https://staging.acme.bo/mcp")

    Context: in this process the client talks to the server in memory, as over stdio: there is
    no HTTP request, so the call acts as whoever `credentials` authenticate on the tool's bus —
    what the process opened, as a stdio server does. At `url` the credentials' headers go with
    the request, and the server authenticates them as it does any caller's.
    """

    kind = DoorKind.MCP

    def __init__(self, gateway: McpGateway, url: str | None = None):
        self._gateway = gateway
        self._url = url
        self._tools: dict[type, tuple[str, Operation]] | None = None
        self._server: Any = None

    @property
    def remote(self) -> bool:
        return self._url is not None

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
                "An MCP door needs FastMCP: pip install 'sincpro-framework[mcp]'"
            ) from error
        if self._url is not None:
            return StreamableHttpTransport(
                self._url, headers=dict(credentials.headers) if credentials else None
            )
        if self._server is None:
            self._server = self._gateway.server()
        return self._server

    async def _called(self, target: Any, tool: str, arguments: dict[str, Any]) -> Any:
        """One tool call on a client opened for it — its result, an error included."""
        from fastmcp import Client  # pyright: ignore[reportMissingImports]

        async with Client(target) as client:
            return await client.call_tool(tool, arguments, raise_on_error=False)

    def __call__(
        self, dto: Any, response: Any = None, credentials: Credentials | None = None
    ) -> Any:
        """`dto` as one tool call, as whoever `credentials` say.

        1. The tool the gateway publishes it as — refused when it publishes none.
        2. In this process, the call inside the identity `credentials` authenticate on the
           tool's bus — a failure to authenticate `Refused` as every door refuses it; at `url`,
           the credentials as the request's headers.
        Final: the tool's structured content answered as `response`; a tool error `Refused`
        with the problem it carries.
        """
        found = self._tools_now().get(type(dto))
        if found is None:
            raise exceptions.ProgrammingError(
                f"{type(dto).__name__} has no MCP tool on this gateway: send it through a door "
                "that publishes it"
            )
        tool, operation = found
        target = self._target(credentials)
        with ExitStack() as acting:
            if not self.remote:
                try:
                    acting.enter_context(
                        security.authenticated_as(operation.bus, credentials)
                    )
                except Exception as error:
                    problem = problem_of(error)
                    raise exceptions.Refused(self.kind, problem, problem.body()) from error
            arguments = TypeAdapter(type(dto)).dump_python(dto, mode="json")
            result = asyncio.run(self._called(target, tool, arguments))
        told = result.structured_content or {}
        if result.is_error:
            if "kind" not in told:
                told = {"text": " ".join(getattr(one, "text", "") for one in result.content)}
            raise exceptions.Refused(self.kind, told_problem(told), told)
        return answered_as(response, told)

    def __str__(self) -> str:
        return f"{self.kind}-remote" if self.remote else str(self.kind)


def door_through(gateway: Gateway, remote: str | None) -> Door:
    """The door of a gateway's wire — at `remote` when given, in this process otherwise.

    Context: FastAPI is imported only for a gateway whose wire is REST and that is not the
    catalog's — one that is a `FastApiGateway` already loaded it. A wire with no door yet (gRPC,
    a queue) is refused, naming it.
    """
    if isinstance(gateway, RestGateway):
        return RestDoor(gateway, base_url=remote)
    if isinstance(gateway, RpcGateway):
        return RpcDoor(gateway, base_url=remote)
    if isinstance(gateway, McpGateway):
        return McpDoor(gateway, url=f"{remote.rstrip('/')}/mcp" if remote else None)
    if gateway.wire_name == "rest":
        from sincpro_framework.entrypoints import FastApiGateway

        if isinstance(gateway, FastApiGateway):
            return RestDoor(gateway, base_url=remote)
    raise exceptions.ProgrammingError(
        f"{type(gateway).__name__} ({gateway.wire_name}) has no door yet: a scenario reaches "
        "REST, JSON-RPC and MCP — send it through the bus"
    )


def doors(
    buses: Sequence[UseFramework],
    through: Sequence[Gateway | Door] = (),
    sends: Sequence[type] = (),
    remote: str | None = None,
) -> list[Door]:
    """The doors a scenario runs through — the bus, and each gateway that publishes every
    Command it sends.

        doors([payments], [api, rpc, mcp], sends=[CommandCollect])
        ->  [bus, rest, rpc, mcp]
        doors([payments], [api, mcp], sends=[CommandCollect, CommandReverse])
        ->  [bus, rest]                   MCP does not publish CommandReverse
        doors([payments], [RestDoor(api, app=app)], sends=[CommandCollect])
        ->  [bus, rest]                   through the project's own app
        doors([], [api], sends=[CommandCollect], remote="https://staging.acme.bo")
        ->  [rest-remote]                 the services run elsewhere: no bus here

    1. The bus door — unless the scenario runs at services elsewhere (`remote`); a Command
       none of `buses` answers is refused: the scenario would fail on its first step.
    2. A door for each gateway (`door_through`), at `remote` when given; a door given as it is
       is kept — the project's own app, its own base URL.
    Final: the doors that publish every Command of `sends` — a use case published nowhere runs
    on the bus alone.
    """
    found: list[Door] = []
    if remote is None:
        bus_door = BusDoor(buses)
        unanswered = [
            command.__name__ for command in sends if not bus_door.publishes(command)
        ]
        if unanswered:
            names = ", ".join(bus.name for bus in buses)
            raise exceptions.ProgrammingError(
                f"{', '.join(unanswered)}: answered by none of the buses ({names})"
            )
        found.append(bus_door)
    for one in through:
        door = door_through(one, remote) if isinstance(one, Gateway) else one
        if all(door.publishes(command) for command in sends):
            found.append(door)
    return found
