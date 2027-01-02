"""Every entrypoint authenticates by itself when the bus is guarded — JSON-RPC, gRPC, MCP, an ASGI
app of the project's and a call to another service — with the same providers, and refuses the
same way each protocol's clients already understand.

The incidents: a guarded use case reached through a wire that never asked who was calling; a
refusal answered with a code no client branches on; an identity claimed in a request context
believed; a bus nobody guards suddenly refusing.
"""

import asyncio
import json
from collections.abc import Iterator, Mapping
from typing import Any

import grpc
import pytest
from google.protobuf.struct_pb2 import Struct
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient
from structlog.testing import capture_logs

from sincpro_framework import BoundedContext, DataTransferObject, Feature
from sincpro_framework.common.serialization import rebuilt
from sincpro_framework.context import use_context
from sincpro_framework.context.adapters.stores import KeyValueContexts
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.entrypoints import GrpcGateway, RpcGateway
from sincpro_framework.entrypoints.adapters.grpc.wire import (
    scalar_to_struct,
    struct_to_scalar,
)
from sincpro_framework.entrypoints.adapters.mcp.auth import (
    acting_for_tool_call,
    token_verifier,
)
from sincpro_framework.entrypoints.adapters.mcp.mcp import fastmcp_callable
from sincpro_framework.entrypoints.adapters.rpc.errors import (
    PERMISSION_DENIED,
    UNAUTHENTICATED,
)
from sincpro_framework.entrypoints.domain.bindings import GrpcBinding, RpcBinding
from sincpro_framework.entrypoints.domain.surface import Exposure
from sincpro_framework.plugins.auth import (
    AccessControl,
    AuthProvider,
    Credentials,
    CredentialTransport,
    Identity,
    IdentityKind,
    IdentityMiddleware,
    Permission,
    security,
)
from sincpro_framework.plugins.auth.common.domain import exceptions
from sincpro_framework.plugins.auth.server import ApiKey
from sincpro_framework.plugins.auth.server.adapters.api_keys import (
    ApiKeyProvider,
    InMemoryApiKeys,
)
from sincpro_framework.plugins.auth.server.adapters.service_tokens import (
    HEADER,
    ServiceTokenProvider,
    SystemCalls,
)
from sincpro_framework.plugins.auth.server.adapters.static_tokens import StaticProvider
from sincpro_framework.remote_execution.domain.payload import Payload
from sincpro_framework.remote_execution.services.hosted_execution import execute_hosted
from sincpro_framework.test_environment.unit import AuthProviderContract


class BillingPermission(Permission):
    ISSUE = "billing.invoice.issue"
    AUDIT = "billing.audit"


class CommandIssue(DataTransferObject):
    total: int = 1


class CommandHealth(DataTransferObject):
    pass


class Issued(DataTransferObject):
    by: str


class _Challenging(StaticProvider):
    def challenge(self) -> str | None:
        return 'Bearer realm="billing"'


ISSUER = Identity.user("user:1", tenant="bo", permissions={BillingPermission.ISSUE})
CLERK = Identity.user("user:2", tenant="bo")


def _guarded(
    name: str = "wired-billing",
) -> tuple[BoundedContext, AccessControl[BillingPermission]]:
    auth = AccessControl[BillingPermission](
        providers=[_Challenging({"t-issuer": ISSUER, "t-clerk": CLERK})]
    )
    billing = BoundedContext(name, log_after_execution=False)

    @billing.feature(CommandIssue)
    @auth.requires(BillingPermission.ISSUE)
    class Issue(Feature):
        def execute(self, dto: CommandIssue) -> Issued:
            return Issued(by=security.identity.subject)

    @billing.feature(CommandHealth)
    class Health(Feature):
        def execute(self, dto: CommandHealth) -> Issued:
            return Issued(by=security.identity.subject)

    auth.on(billing)
    return billing, auth


def _bearer(token: str) -> dict[str, str]:
    return {"authorization": f"Bearer {token}"}


# JSON-RPC


@pytest.fixture
def rpc() -> TestClient:
    billing, _ = _guarded()
    gateway = RpcGateway({"billing": billing})
    gateway.bind(CommandIssue, RpcBinding()).bind(CommandHealth, RpcBinding())
    return TestClient(gateway.app())


def _call(method: str, request_id: int = 1) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "method": method, "params": {}}


ISSUE_METHOD = "billing.issue"
HEALTH_METHOD = "billing.health"


def test_rpc_asks_nobody_to_authenticate_with_401_and_where(rpc: TestClient) -> None:
    answer = rpc.post("/rpc", json=_call(ISSUE_METHOD))
    assert answer.status_code == 401
    assert answer.headers["www-authenticate"] == 'Bearer realm="billing"'
    assert answer.json()["error"]["code"] == UNAUTHENTICATED


def test_rpc_runs_as_the_token_and_refuses_what_it_lacks(rpc: TestClient) -> None:
    ran = rpc.post("/rpc", json=_call(ISSUE_METHOD), headers=_bearer("t-issuer"))
    assert ran.json()["result"] == {"by": "user:1"}
    refused = rpc.post("/rpc", json=_call(ISSUE_METHOD), headers=_bearer("t-clerk"))
    assert refused.status_code == 200
    error = refused.json()["error"]
    assert error["code"] == PERMISSION_DENIED
    assert error["data"]["requirement"] == BillingPermission.ISSUE


def test_rpc_answers_a_batch_item_by_item(rpc: TestClient) -> None:
    replies = rpc.post("/rpc", json=[_call(ISSUE_METHOD, 1), _call(HEALTH_METHOD, 2)]).json()
    by_id = {one["id"]: one for one in replies}
    assert by_id[1]["error"]["code"] == UNAUTHENTICATED
    assert by_id[2]["result"] == {"by": "anonymous"}


def test_rpc_refuses_a_forged_token_and_never_believes_the_body_context(
    rpc: TestClient,
) -> None:
    forged = rpc.post("/rpc", json=_call(ISSUE_METHOD), headers=_bearer("stolen"))
    assert forged.status_code == 401
    claimed = {**_call(ISSUE_METHOD), "context": {"identity": ISSUER.model_dump(mode="json")}}
    assert rpc.post("/rpc", json=claimed).status_code == 401


def test_a_bus_nobody_guards_answers_as_before() -> None:
    plain = BoundedContext("plain-billing", log_after_execution=False)

    @plain.feature(CommandIssue)
    class Issue(Feature):
        def execute(self, dto: CommandIssue) -> Issued:
            return Issued(by=security.identity.subject)

    gateway = RpcGateway({"billing": plain}, exposure=Exposure.CATALOG)
    client = TestClient(gateway.app())
    assert client.post("/rpc", json=_call(ISSUE_METHOD)).json()["result"] == {
        "by": "anonymous"
    }


# gRPC


@pytest.fixture
def grpc_channel() -> Iterator[grpc.Channel]:
    billing, _ = _guarded("grpc-billing")
    gateway = GrpcGateway({"billing": billing}).bind(CommandIssue, GrpcBinding())
    server = gateway.server(max_workers=2)
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    channel = grpc.insecure_channel(f"127.0.0.1:{port}")
    yield channel
    channel.close()
    server.stop(None)


def _grpc_call(channel: grpc.Channel, token: str | None) -> dict[str, Any]:
    call = channel.unary_unary(
        "/billing.v1.BillingService/Issue",
        request_serializer=Struct.SerializeToString,
        response_deserializer=Struct.FromString,
    )
    metadata = (("authorization", f"Bearer {token}"),) if token else None
    return struct_to_scalar(call(scalar_to_struct({}), metadata=metadata))


def test_grpc_answers_the_codes_its_clients_branch_on(grpc_channel: grpc.Channel) -> None:
    assert _grpc_call(grpc_channel, "t-issuer") == {"by": "user:1"}
    for token, code in (
        (None, grpc.StatusCode.UNAUTHENTICATED),
        ("t-clerk", grpc.StatusCode.PERMISSION_DENIED),
    ):
        with pytest.raises(grpc.RpcError) as refused:
            _grpc_call(grpc_channel, token)
        assert refused.value.code() == code
    with pytest.raises(grpc.RpcError) as nobody:
        _grpc_call(grpc_channel, None)
    refusal: Any = nobody.value
    trailing = {str(key): str(value) for key, value in refusal.trailing_metadata()}
    assert trailing["www-authenticate"] == 'Bearer realm="billing"'
    assert json.loads(trailing["sp-auth-refusal"])["kind"] == "unauthenticated"


# MCP — FastMCP is an optional extra the CI does not install: these skip without it


class _Request:
    def __init__(self, headers: Mapping[str, str]) -> None:
        self.scope = {
            "type": "http",
            "method": "POST",
            "path": "/mcp",
            "query_string": b"",
            "headers": [(name.encode(), value.encode()) for name, value in headers.items()],
        }


def _as_mcp_http_call(monkeypatch: pytest.MonkeyPatch, headers: Mapping[str, str]) -> None:
    from fastmcp.server import dependencies  # pyright: ignore[reportMissingImports]

    monkeypatch.setattr(dependencies, "get_access_token", lambda: None)
    monkeypatch.setattr(dependencies, "get_http_request", lambda: _Request(headers))


def _mcp_issue(billing: BoundedContext) -> Any:
    from sincpro_framework.entrypoints.services.catalog import Catalog

    operation = next(
        one for one in Catalog(billing).get_scalar_use_cases() if one.name == "CommandIssue"
    )
    return fastmcp_callable(operation, billing)


def test_an_mcp_tool_call_acts_as_whoever_the_request_says(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("fastmcp")
    billing, _ = _guarded("mcp-billing")
    issue = _mcp_issue(billing)
    _as_mcp_http_call(monkeypatch, _bearer("t-issuer"))
    assert asyncio.run(issue()) == {"by": "user:1"}
    _as_mcp_http_call(monkeypatch, _bearer("t-clerk"))
    refused = asyncio.run(issue())
    assert refused.is_error
    assert refused.structured_content["kind"] == "permission_denied"
    assert refused.structured_content["next_step"] == "ask_for_access"
    assert refused.structured_content["extensions"] == {
        "requirement": "billing.invoice.issue"
    }


def test_fastmcp_verifies_bearers_with_the_buses_providers() -> None:
    pytest.importorskip("fastmcp")
    _, auth = _guarded("verified-billing")
    verifier = token_verifier(auth)
    verified = asyncio.run(verifier.verify_token("t-issuer"))
    assert verified is not None and verified.subject == "user:1"
    assert asyncio.run(verifier.verify_token("stolen")) is None
    assert asyncio.run(verifier.verify_token("")) is None


def test_an_mcp_tool_call_reads_the_identity_the_verifier_put_in_the_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("fastmcp")
    from fastmcp.server import dependencies  # pyright: ignore[reportMissingImports]

    billing, auth = _guarded("token-billing")
    verified = asyncio.run(token_verifier(auth).verify_token("t-issuer"))
    monkeypatch.setattr(dependencies, "get_access_token", lambda: verified)
    assert asyncio.run(_mcp_issue(billing)()) == {"by": "user:1"}


def test_a_verified_mcp_call_keeps_what_arrived_for_the_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FastMCP's verifier already authenticated the bearer: the call acts as that identity, and
    what arrived stays readable — a tenant named by its subdomain, the bearer for an exchange.
    """
    pytest.importorskip("fastmcp")
    from fastmcp.server import dependencies  # pyright: ignore[reportMissingImports]

    billing, auth = _guarded("arrived-billing")
    verified = asyncio.run(token_verifier(auth).verify_token("t-issuer"))
    monkeypatch.setattr(dependencies, "get_access_token", lambda: verified)
    monkeypatch.setattr(
        dependencies,
        "get_http_request",
        lambda: _Request({**_bearer("t-issuer"), "host": "acme.app.sincpro.com"}),
    )
    with acting_for_tool_call(billing) as identity:
        arrived = security.credentials
        assert identity.subject == "user:1" and security.presented == "t-issuer"
        assert arrived is not None and arrived.headers["host"] == "acme.app.sincpro.com"


# An ASGI app of the project's — FastAPI, Starlette


def _project_app(
    billing: BoundedContext, auth: AccessControl[BillingPermission]
) -> TestClient:
    async def issue(request: Request) -> JSONResponse:
        answer = await asyncio.to_thread(billing, CommandIssue(), Issued)
        assert answer is not None
        return JSONResponse({"by": answer.by})

    app = Starlette(routes=[Route("/invoices", issue, methods=["POST"])])
    app.add_middleware(IdentityMiddleware, access=auth)
    return TestClient(app)


def test_a_project_app_acts_as_the_request_and_answers_refusals_by_status() -> None:
    billing, auth = _guarded("asgi-billing")
    client = _project_app(billing, auth)
    assert client.post("/invoices", headers=_bearer("t-issuer")).json() == {"by": "user:1"}
    nobody = client.post("/invoices")
    assert nobody.status_code == 401
    assert nobody.headers["www-authenticate"] == 'Bearer realm="billing"'
    denied = client.post("/invoices", headers=_bearer("t-clerk"))
    assert (denied.status_code, denied.json()["error"]["requirement"]) == (
        403,
        BillingPermission.ISSUE,
    )
    assert client.post("/invoices", headers=_bearer("stolen")).status_code == 401


def test_a_call_handed_no_credentials_keeps_what_arrived_at_an_outer_layer() -> None:
    """A gateway called in process inside a project's app (`RpcGateway.handle`) hands no
    credentials: what `IdentityMiddleware` holds stays."""
    billing, _ = _guarded("arrived-outer")
    arrived = Credentials(transport="http", headers={"x-tenant-id": "acme"})
    with security.as_authenticated(Identity.anonymous(), arrived):
        with security.authenticated_as(billing, None):
            assert security.credentials is arrived
        with security.as_authenticated(Identity.anonymous(), None):
            assert security.credentials is arrived and security.presented is None


def test_a_project_app_keeps_what_arrived_for_the_call() -> None:
    _, auth = _guarded("asgi-arrived")

    async def where(request: Request) -> JSONResponse:
        arrived = security.credentials
        host = None if arrived is None else arrived.headers.get("host")
        return JSONResponse({"host": host, "presented": security.presented})

    app = Starlette(routes=[Route("/where", where)])
    app.add_middleware(IdentityMiddleware, access=auth)
    client = TestClient(app, base_url="https://acme.app.sincpro.com")
    assert client.get("/where", headers=_bearer("t-issuer")).json() == {
        "host": "acme.app.sincpro.com",
        "presented": "t-issuer",
    }


# A call to another service


def test_the_identity_crosses_to_another_service_signed_and_nothing_else_does() -> None:
    keys = {"2026-09": "a-secret-both-services-share"}
    caller_auth = AccessControl[BillingPermission](
        providers=[StaticProvider({"t-issuer": ISSUER}), ServiceTokenProvider("orders", keys)]
    )
    caller = BoundedContext("orders", log_after_execution=False)
    caller_auth.on(caller)
    host, host_auth = _guarded("hosted-billing")
    host_auth.providers = (*host_auth.providers, ServiceTokenProvider("billing", keys))

    def hosted(headers: Mapping[str, str]) -> Issued:
        credentials = Credentials(transport="service", headers=headers)
        body = Payload.of("hosted-billing.CommandIssue", CommandIssue()).as_json()
        answer = execute_hosted({host.name: host}, host.name, body, {}, credentials)
        return rebuilt(Payload.from_json(answer).data, Issued)

    with security.as_identity(
        caller_auth.authenticate(Credentials(transport="http", headers=_bearer("t-issuer")))
    ):
        sent = security.identity_headers("hosted-billing")
    assert set(sent) == {HEADER}
    assert hosted(sent).by == "user:1"
    with pytest.raises(exceptions.Unauthenticated):
        hosted({})
    with security.as_system("cron"):
        assert security.identity_headers("hosted-billing") == {}


def test_a_call_made_as_the_system_crosses_when_the_tokens_say_so() -> None:
    """`SystemCalls.STAY` (the default) sends nothing and warns once — the peer refuses what
    this process admits; `SystemCalls.CROSS` signs the system and its reason, and the peer acts
    as the system too."""
    keys = {"2026-09": "a-secret-both-services-share"}
    host, host_auth = _guarded("hosted-billing")
    host_auth.providers = (*host_auth.providers, ServiceTokenProvider("billing", keys))

    def hosted(headers: Mapping[str, str]) -> Issued:
        credentials = Credentials(transport="service", headers=headers)
        body = Payload.of("hosted-billing.CommandIssue", CommandIssue()).as_json()
        answer = execute_hosted({host.name: host}, host.name, body, {}, credentials)
        return rebuilt(Payload.from_json(answer).data, Issued)

    def sent_as_system(tokens: ServiceTokenProvider) -> Mapping[str, str]:
        caller = BoundedContext("orders", log_after_execution=False)
        AccessControl[BillingPermission](providers=[tokens]).on(caller)
        with security.as_system("nightly close"):
            return security.identity_headers("hosted-billing")

    staying = ServiceTokenProvider("orders", keys)
    with capture_logs() as logs:
        assert sent_as_system(staying) == {}
        assert sent_as_system(staying) == {}
    warned = [one for one in logs if "leaves orders" in one["event"]]
    assert len(warned) == 1 and warned[0]["log_level"] == "warning"

    crossing = sent_as_system(ServiceTokenProvider("orders", keys, system=SystemCalls.CROSS))
    assert set(crossing) == {HEADER}
    assert hosted(crossing).by == "system"
    vouched = ServiceTokenProvider("billing", keys).authenticate(
        Credentials(transport="service", headers=crossing)
    )
    assert vouched is not None
    assert (vouched.kind, vouched.reason) == (IdentityKind.SYSTEM, "nightly close")


# The providers shipped


def _keys() -> tuple[InMemoryApiKeys, str]:
    store = InMemoryApiKeys()
    secret = store.issue(
        ApiKey(
            subject="apikey:ops-bot",
            tenant="bo",
            permissions=frozenset({BillingPermission.AUDIT}),
        )
    )
    return store, secret


def test_an_api_key_is_kept_by_its_digest_and_read_from_where_clients_send_it() -> None:
    store, secret = _keys()
    provider = ApiKeyProvider(store, query="access_token")
    assert secret not in json.dumps(
        [one.model_dump(mode="json") for one in store._by_digest.values()]
    )
    for credentials in (
        Credentials(transport="http", headers={"x-api-key": secret}),
        Credentials(transport="http", headers={"authorization": f"ApiKey {secret}"}),
        Credentials(transport="http", query={"access_token": secret}),
    ):
        identity = provider.authenticate(credentials)
        assert identity is not None and identity.kind == IdentityKind.SERVICE
    store.revoke(secret)
    with pytest.raises(exceptions.Unauthenticated, match="revoked"):
        provider.authenticate(Credentials(transport="http", headers={"x-api-key": secret}))


def test_a_service_token_is_refused_tampered_expired_or_for_another_audience() -> None:
    keys = {"2026-09": "shared"}
    issuer = ServiceTokenProvider("orders", keys)
    token = issuer.token_for(ISSUER)
    head, claims, signature = token.split(".")
    tampered = ("B" if signature[0] == "A" else "A") + signature[1:]
    for bad in (
        f"{head}.{claims}.{tampered}",
        ServiceTokenProvider("orders", keys, ttl_seconds=-10).token_for(ISSUER),
        ServiceTokenProvider("orders", keys, audience="elsewhere").token_for(ISSUER),
        ServiceTokenProvider("orders", {"old": "other"}).token_for(ISSUER),
        "not-a-token",
    ):
        with pytest.raises(exceptions.Unauthenticated):
            issuer.authenticate(Credentials(transport="service", headers={HEADER: bad}))
    rotated = ServiceTokenProvider("orders", {"2026-08": "older", **keys})
    assert rotated.authenticate(
        Credentials(transport="service", headers={HEADER: issuer.token_for(ISSUER)})
    )


def test_a_service_token_carries_who_acts_and_never_the_claims() -> None:
    issuer = ServiceTokenProvider("orders", {"k": "shared"})
    secretive = ISSUER.model_copy(update={"claims": {"tenant_odoo_token": "do-not-leak"}})
    token = issuer.token_for(secretive)
    assert "do-not-leak" not in token and "do-not-leak" not in json.dumps(
        [
            json.loads(__import__("base64").urlsafe_b64decode(part + "=="))
            for part in token.split(".")[:2]
        ]
    )
    identity = issuer.authenticate(Credentials(transport="service", headers={HEADER: token}))
    assert identity is not None and identity.actor is not None
    assert (identity.subject, identity.actor.subject) == ("user:1", "service:orders")


def test_credentials_are_read_whole_from_an_asgi_scope() -> None:
    credentials = Credentials.from_asgi(
        {
            "type": "http",
            "method": "POST",
            "path": "/rpc",
            "query_string": b"access_token=q-1&x=2",
            "headers": [(b"Authorization", b"Bearer b-1"), (b"cookie", b"session_id=s-1")],
        }
    )
    assert credentials.bearer == "b-1"
    assert credentials.cookies == {"session_id": "s-1"}
    assert credentials.query["access_token"] == "q-1"
    assert (credentials.method, credentials.uri) == ("POST", "/rpc?access_token=q-1&x=2")


@pytest.mark.parametrize(
    "another",
    [
        "greeting=hello world",
        "consent",
        "version=1",
        "path=/shop",
        "city=Potos\xed",
        'theme={"dark": true}',
        "filters[state]=open",
    ],
)
def test_a_cookie_of_another_program_never_takes_the_sessions_with_it(another: str) -> None:
    """A browser sends every cookie of the host, whoever wrote it and however it wrote it."""
    for header in (f"{another}; session_id=s-1", f"session_id=s-1; {another}"):
        credentials = Credentials.from_headers("http", {"Cookie": header})
        assert credentials.cookies["session_id"] == "s-1"


def test_a_quoted_cookie_is_read_as_what_it_says() -> None:
    credentials = Credentials.from_headers("http", {"Cookie": 'token="YWI=\\054"; empty='})
    assert credentials.cookies == {"token": "YWI=,", "empty": ""}


class GrpcCall:
    """What a gRPC server hands a method, with the metadata and the channel of its caller."""

    def __init__(self, certificates: list[bytes]) -> None:
        self.certificates = certificates

    def invocation_metadata(self) -> tuple[tuple[str, str | bytes], ...]:
        return (("authorization", "Bearer b-1"), ("trace-bin", b"\x01"))

    def auth_context(self) -> dict[str, list[bytes]]:
        return {"x509_pem_cert": self.certificates} if self.certificates else {}


def test_credentials_are_read_from_a_grpc_call_with_the_certificate_of_its_channel() -> None:
    verified = Credentials.from_grpc(GrpcCall([b"of the client", b"of its authority"]))
    assert (verified.transport, verified.bearer) == (CredentialTransport.GRPC, "b-1")
    assert verified.peer_certificate == b"of the client"
    assert "trace-bin" not in verified.headers

    assert Credentials.from_grpc(GrpcCall([])).peer_certificate is None


class TestApiKeyProvider(AuthProviderContract):
    def make_provider(self) -> AuthProvider:
        self.store, self.secret = _keys()
        return ApiKeyProvider(self.store)

    def accepted(self) -> Credentials:
        return Credentials(transport="http", headers={"x-api-key": self.secret})

    def foreign(self) -> Credentials:
        return Credentials(transport="http", headers={"authorization": "Bearer t-issuer"})

    def rejected(self) -> Credentials:
        return Credentials(transport="http", headers={"x-api-key": "sk_forged"})

    def granted_permission(self) -> str | None:
        return BillingPermission.AUDIT


class TestServiceTokenProvider(AuthProviderContract):
    provider = ServiceTokenProvider("orders", {"k": "shared"})

    def make_provider(self) -> AuthProvider:
        return self.provider

    def accepted(self) -> Credentials:
        return Credentials(
            transport="service", headers={HEADER: self.provider.token_for(ISSUER)}
        )

    def foreign(self) -> Credentials:
        return Credentials(transport="http", headers={"x-api-key": "k"})

    def rejected(self) -> Credentials:
        return Credentials(transport="service", headers={HEADER: "a.b.c"})

    def granted_permission(self) -> str | None:
        return BillingPermission.ISSUE


def test_every_door_authenticates_on_the_store_of_the_bus_it_guards() -> None:
    """The incident: a sign-out on a bounded context with a store of its own held for REST and
    JSON-RPC — `security.authenticated_as` — and not for a project's ASGI app, whose
    `IdentityMiddleware` read the process's store: the revoked session was let in there."""
    own = KeyValueContexts(InMemoryKeyValue())
    seen: list[Any] = []

    class SeeingStore(AuthProvider):
        name = "sees-store"

        def authenticate(self, credentials: Credentials) -> Identity | None:
            seen.append(use_context().store())
            return ISSUER

    members = BoundedContext("members-middleware-store", log_after_execution=False)
    members.store_context_in(own)
    auth = AccessControl[BillingPermission](providers=[SeeingStore()])
    auth.on(members)

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Any) -> None:
        return None

    scope = {"type": "http", "method": "GET", "path": "/", "headers": []}
    asyncio.run(IdentityMiddleware(app, access=auth)(scope, receive, send))
    with security.authenticated_as(members, Credentials(transport="http")):
        pass
    assert seen == [own, own]
