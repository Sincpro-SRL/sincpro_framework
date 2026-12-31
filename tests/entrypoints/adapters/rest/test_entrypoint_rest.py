"""The REST wire: every use case of N buses as an HTTP resource with an OpenAPI document — and the
integration every gateway shares: automatic mode, include / exclude / layers / `internal`, and the
app or routes handed back for the project's own middleware.

The incidents: a use case published that was meant to stay inside; a URL that changes when a
Feature becomes an ApplicationService; an OpenAPI document whose references point nowhere, so no
client generates; a failure answered with the inside of the process.
"""

import json
from collections.abc import Iterator
from enum import StrEnum
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.routing import Mount
from starlette.testclient import TestClient

from sincpro_framework import (
    ApplicationService,
    BoundedContext,
    DataTransferObject,
    Feature,
    ReadOnly,
)
from sincpro_framework.common.naming import kebab
from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.query import Query
from sincpro_framework.entrypoints import (
    GrpcGateway,
    McpGateway,
    Profile,
    RestGateway,
    RpcGateway,
    internal,
)
from sincpro_framework.plugins.auth import AccessControl, Identity, Permission
from sincpro_framework.plugins.auth.server.adapters.static_tokens import StaticProvider


class BillingPermission(Permission):
    ISSUE = "billing.invoice.issue"


class CommandIssueInvoice(DataTransferObject):
    total: int
    customer: str = "c-1"


class Issued(DataTransferObject):
    number: str
    total: int


class QueryInvoices(Query):
    customer: str | None = None


class Invoices(DataTransferObject):
    customer: str | None
    limit: int


class QueryInvoice(ReadOnly):
    invoice_id: str


class Invoice(DataTransferObject):
    invoice_id: str


class CommandReconcile(DataTransferObject):
    pass


class CommandCheckout(DataTransferObject):
    total: int


class CommandFail(DataTransferObject):
    how: str


class CommandListOrders(DataTransferObject):
    pass


class Orders(DataTransferObject):
    count: int


def _billing(auth: AccessControl[BillingPermission] | None = None) -> BoundedContext:
    billing = BoundedContext("sincpro-billing", log_after_execution=False)

    def guarded(cls: type) -> type:
        return auth.requires(BillingPermission.ISSUE)(cls) if auth else cls

    @billing.feature(CommandIssueInvoice)
    @guarded
    class IssueInvoice(Feature):
        """Issue an invoice for a customer."""

        def execute(self, dto: CommandIssueInvoice) -> Issued:
            return Issued(number="F-1", total=dto.total)

    @billing.feature(QueryInvoices)
    class ListInvoices(Feature):
        def execute(self, dto: QueryInvoices) -> Invoices:
            return Invoices(customer=dto.customer, limit=dto.criteria.limit)

    @billing.feature(QueryInvoice)
    class GetInvoice(Feature):
        def execute(self, dto: QueryInvoice) -> Invoice:
            return Invoice(invoice_id=dto.invoice_id)

    @billing.feature(CommandReconcile)
    @internal
    class Reconcile(Feature):
        def execute(self, dto: CommandReconcile) -> None: ...

    @billing.app_service(CommandCheckout)
    class Checkout(ApplicationService):
        def execute(self, dto: CommandCheckout) -> Issued | None:
            return self.feature_bus.execute(CommandIssueInvoice(total=dto.total), Issued)

    @billing.feature(CommandFail)
    class Fail(Feature):
        def execute(self, dto: CommandFail) -> None:
            if dto.how == "stale":
                raise exceptions.StaleAggregate("invoice F-1 was written by someone else")
            if dto.how == "domain":
                raise exceptions.DomainError("an invoice has to balance")
            raise RuntimeError("postgres://admin:hunter2@db — never to the caller")

    if auth is not None:
        auth.on(billing)
    return billing


def _sales() -> BoundedContext:
    sales = BoundedContext("sales", log_after_execution=False)

    @sales.feature(CommandListOrders)
    class ListOrders(Feature):
        def execute(self, dto: CommandListOrders) -> Orders:
            return Orders(count=3)

    @sales.feature(CommandIssueInvoice)
    class IssueSalesInvoice(Feature):
        def execute(self, dto: CommandIssueInvoice) -> Issued:
            return Issued(number="S-1", total=dto.total)

    return sales


@pytest.fixture
def client() -> Iterator[TestClient]:
    rest = RestGateway([_billing(), _sales()], profile=Profile.RPC, prefix="/api/v1")
    rest.route(QueryInvoice, "GET /invoices/{invoice_id}")
    yield TestClient(rest.app())


# The routes


def test_names_become_paths_in_kebab_case() -> None:
    assert kebab("CommandIssueInvoice") == "command-issue-invoice"
    assert kebab("HTTPRequestLog") == "http-request-log"
    assert kebab("Query2Invoices") == "query2-invoices"


def test_automatic_mode_publishes_every_bus_under_its_name(client: TestClient) -> None:
    issued = client.post("/api/v1/sincpro-billing/command-issue-invoice", json={"total": 10})
    assert issued.json() == {"number": "F-1", "total": 10}
    sold = client.post("/api/v1/sales/command-list-orders")
    assert sold.json() == {"count": 3}


def test_a_query_is_a_get_its_criteria_json_in_the_query_string(client: TestClient) -> None:
    criteria = json.dumps({"pagination": {"limit": 7}})
    got = client.get(
        "/api/v1/sincpro-billing/query-invoices",
        params={"customer": "c-9", "criteria": criteria},
    )
    assert got.json() == {"customer": "c-9", "limit": 7}
    by_body = client.post(
        "/api/v1/sincpro-billing/query-invoices",
        json={"customer": "c-9", "criteria": {"pagination": {"limit": 7}}},
    )
    assert by_body.json() == got.json()


def test_a_command_is_never_a_get(client: TestClient) -> None:
    assert client.get("/api/v1/sincpro-billing/command-issue-invoice").status_code == 405


def test_a_route_of_the_projects_takes_its_fields_from_the_path(client: TestClient) -> None:
    assert client.get("/api/v1/sincpro-billing/invoices/F-7").json() == {"invoice_id": "F-7"}


def test_the_layer_is_never_in_the_url(client: TestClient) -> None:
    checkout = client.post("/api/v1/sincpro-billing/command-checkout", json={"total": 5})
    assert checkout.json() == {"number": "F-1", "total": 5}


def test_the_prefix_goes_before_what_a_client_calls_and_not_before_the_probes() -> None:
    api = RestGateway([_billing()], profile=Profile.RPC, prefix="api/v1/")
    client = TestClient(api.group("sincpro-billing", prefix="/billing", version="v2").app())

    assert client.post("/api/v1/v2/billing/command-checkout", json={"total": 5}).is_success
    assert client.get("/api/v1/client-contract/sincpro-billing.json").is_success
    assert client.get("/healthz").is_success and client.get("/readyz").is_success


def test_it_is_served_by_uvicorn_to_try_it(monkeypatch: pytest.MonkeyPatch) -> None:
    served: list[tuple[Any, dict[str, Any]]] = []
    monkeypatch.setattr("uvicorn.run", lambda app, **asked: served.append((app, asked)))

    RestGateway([_sales()], profile=Profile.RPC).run(port=8000, log_level="warning")

    [(app, asked)] = served
    assert TestClient(app).post("/sales/command-list-orders").json() == {"count": 3}
    assert asked == {"host": "127.0.0.1", "port": 8000, "log_level": "warning"}


# What a failure answers


@pytest.mark.parametrize(
    ("body", "status", "kind"),
    [
        ({"how": "stale"}, 409, "conflict"),
        ({"how": "domain"}, 422, "domain"),
        ({"how": "boom"}, 500, "internal"),
        ({}, 422, "invalid"),
    ],
)
def test_each_failure_answers_its_status_and_never_the_inside(
    client: TestClient, body: dict[str, Any], status: int, kind: str
) -> None:
    answered = client.post("/api/v1/sincpro-billing/command-fail", json=body)
    assert (answered.status_code, answered.json()["kind"]) == (status, kind)
    assert "hunter2" not in answered.text


def test_a_field_sent_where_the_method_does_not_read_it_is_refused_never_dropped(
    client: TestClient,
) -> None:
    in_the_query = client.post(
        "/api/v1/sincpro-billing/command-issue-invoice?total=9", json={"total": 5}
    )
    in_a_get_body = client.request(
        "GET", "/api/v1/sincpro-billing/query-invoices", json={"customer": "c-9"}
    )
    elsewhere = client.post(
        "/api/v1/sincpro-billing/command-issue-invoice?utm_source=mail", json={"total": 5}
    )

    assert (in_the_query.status_code, in_a_get_body.status_code) == (422, 422)
    assert "total" in in_the_query.text and "customer" in in_a_get_body.text
    assert elsewhere.status_code == 200  # no field of the DTO: nothing is lost


def test_a_body_that_is_not_json_is_a_400(client: TestClient) -> None:
    answered = client.post(
        "/api/v1/sincpro-billing/command-issue-invoice",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )
    assert answered.status_code == 400


# Auth


def test_rest_authenticates_like_every_wire_and_documents_what_is_required() -> None:
    auth = AccessControl[BillingPermission](
        providers=[
            StaticProvider(
                {"t-1": Identity.user("user:1", permissions={BillingPermission.ISSUE})}
            )
        ]
    )
    app = RestGateway([_billing(auth)], profile=Profile.RPC).app()
    client = TestClient(app)
    path = "/sincpro-billing/command-issue-invoice"
    assert client.post(path, json={"total": 1}).status_code == 401
    ok = client.post(path, json={"total": 1}, headers={"authorization": "Bearer t-1"})
    assert ok.status_code == 200
    document = app.openapi()
    operation = document["paths"][path]["post"]
    assert operation["x-sincpro-requires"] == ["billing.invoice.issue"]
    assert operation["security"] == [{"static": []}]
    schemes = document["components"]["securitySchemes"]
    assert schemes == {"static": {"type": "http", "scheme": "bearer"}}


# The OpenAPI document


def _references(node: Any) -> Iterator[str]:
    """Every pointer of `node`: under a `$ref`, and in a discriminator's `mapping`."""
    if isinstance(node, dict):
        for value in node.values():
            yield from _references(value)
    elif isinstance(node, list):
        for one in node:
            yield from _references(one)
    elif isinstance(node, str) and node.startswith("#/"):
        yield node


def _document(*buses: BoundedContext) -> dict[str, Any]:
    """The OpenAPI document of every use case of these buses."""
    return RestGateway(list(buses), profile=Profile.RPC).app().openapi()


def test_every_reference_of_the_document_points_to_a_model_it_has() -> None:
    document = _document(_billing(), _sales())
    assert document["openapi"] == "3.1.0"
    models = document["components"]["schemas"]
    for reference in _references(document):
        assert reference.startswith("#/components/schemas/"), reference
        assert reference.rsplit("/", 1)[-1] in models, reference


def test_an_operation_id_is_unique_even_for_one_name_on_two_buses() -> None:
    document = _document(_billing(), _sales())
    ids = [
        operation["operationId"]
        for item in document["paths"].values()
        for operation in item.values()
    ]
    assert len(ids) == len(set(ids))
    assert {"sincpro-billing_CommandIssueInvoice", "sales_CommandIssueInvoice"} <= set(ids)


def test_a_query_is_documented_as_query_parameters_its_criteria_as_json() -> None:
    document = _document(_billing())
    get = document["paths"]["/sincpro-billing/query-invoices"]["get"]
    by_name = {one["name"]: one for one in get["parameters"]}
    assert by_name["customer"]["schema"]["anyOf"][0]["type"] == "string"
    assert "application/json" in by_name["criteria"]["content"]


def test_an_enum_is_documented_as_the_text_the_wire_reads() -> None:
    class Status(StrEnum):
        DRAFT = "draft"
        ISSUED = "issued"

    class QueryCount(Query):
        status: Status = Status.DRAFT

    class Counted(DataTransferObject):
        status: Status

    bus = BoundedContext("billing", log_after_execution=False)

    @bus.feature(QueryCount)
    class Count(Feature):
        def execute(self, dto: QueryCount) -> Counted:
            return Counted(status=dto.status)

    app = RestGateway([bus], profile=Profile.RPC).app()
    get = app.openapi()["paths"]["/billing/query-count"]["get"]
    [status] = [one for one in get["parameters"] if one["name"] == "status"]
    answered = TestClient(app).get("/billing/query-count", params={"status": "issued"})

    assert "content" not in status  # never JSON: `"issued"`
    assert status["schema"]["enum"] == ["draft", "issued"]
    assert answered.json() == {"status": "issued"}


# What every gateway shares


def test_internal_is_on_no_wire() -> None:
    billing = _billing()
    assert not any("reconcile" in path for path in _document(billing)["paths"])
    assert not any("CommandReconcile" in name for name in RpcGateway([billing]).methods())
    assert not any("CommandReconcile" in path for path in GrpcGateway([billing]).methods())
    assert "CommandReconcile" not in McpGateway([billing]).tool_names()
    assert billing(CommandReconcile()) is None


def test_exclude_include_and_layers_narrow_what_a_wire_publishes() -> None:
    narrowed = (
        RestGateway(profile=Profile.RPC)
        .add(_billing(), exclude=[CommandFail])
        .add("ventas", _sales(), include=[CommandListOrders])
    )
    paths = set(narrowed.app().openapi()["paths"])
    assert "/sincpro-billing/command-fail" not in paths
    assert (
        paths & {"/ventas/command-list-orders"}
        and "/ventas/command-issue-invoice" not in paths
    )
    apps_only = RestGateway([_billing()], layers=("app_services",), profile=Profile.RPC)
    assert list(apps_only.app().openapi()["paths"]) == ["/sincpro-billing/command-checkout"]


def test_each_wire_makes_a_buses_name_fit_for_it() -> None:
    billing = _billing()
    assert list(RpcGateway([billing]).catalogs) == ["sincpro-billing"]
    assert list(GrpcGateway([billing]).catalogs) == ["sincpro_billing"]
    assert list(RestGateway([billing]).catalogs) == ["sincpro-billing"]


def test_it_is_mounted_in_an_app_of_the_projects_with_its_middleware() -> None:
    seen: list[str] = []

    class Recording:
        def __init__(self, app: Any) -> None:
            self.app = app

        async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
            if scope["type"] == "http":
                seen.append(scope["path"])
            await self.app(scope, receive, send)

    app = Starlette(
        routes=[Mount("/api", app=RestGateway([_sales()], profile=Profile.RPC).app())],
        middleware=[Middleware(Recording)],
    )
    client = TestClient(app)
    assert client.post("/api/sales/command-list-orders").json() == {"count": 3}
    assert client.get("/api/openapi.json").json()["openapi"] == "3.1.0"
    assert seen == ["/api/sales/command-list-orders", "/api/openapi.json"]


def test_the_document_is_tagged_by_its_content_and_a_client_that_holds_it_gets_304(
    client: TestClient,
) -> None:
    first = client.get("/openapi.json")
    tag = first.headers["etag"]

    assert client.get("/openapi.json").headers["etag"] == tag
    revalidated = client.get("/openapi.json", headers={"If-None-Match": tag})
    assert (revalidated.status_code, revalidated.content) == (304, b"")
    assert client.get("/openapi.json", headers={"If-None-Match": '"old"'}).status_code == 200


def test_the_docs_page_and_the_health_check_are_served(client: TestClient) -> None:
    assert "swagger-ui" in client.get("/docs").text
    assert client.get("/healthz").json() == {"status": "ok"}


def test_one_class_name_with_two_shapes_on_two_buses_documents_each_shape() -> None:
    """Two contexts may name a use case alike with different fields; each operation points at
    its own schema, never at the other's."""

    def bus_with(name: str, field: str) -> BoundedContext:
        command = type(
            "CommandCreate", (DataTransferObject,), {"__annotations__": {field: str}}
        )
        bus = BoundedContext(name, log_after_execution=False)

        @bus.feature(command)
        class Create(Feature):
            def execute(self, dto: Any) -> None:
                return None

        return bus

    document = _document(bus_with("ledger", "account"), bus_with("store", "sku"))
    models = document["components"]["schemas"]
    fields = {}
    for path, item in document["paths"].items():
        reference = item["post"]["requestBody"]["content"]["application/json"]["schema"][
            "$ref"
        ]
        fields[path] = set(models[reference.rsplit("/", 1)[-1]]["properties"])

    assert fields == {"/ledger/command-create": {"account"}, "/store/command-create": {"sku"}}
