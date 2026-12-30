"""A client generated from the contract a service exports, called against that service: each
Command arrives as the caller set it, each answer comes back typed, and a failure says what the
service said of it."""

import importlib.util
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from types import ModuleType
from typing import Any, Literal

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import Field, ValidationError

from sincpro_framework import DataTransferObject, Feature, ReadOnly, UseFramework
from sincpro_framework.common.failures import problem_of
from sincpro_framework.context import use_context
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Entity, EntityReads, ResponsePaginatedQuery, Search
from sincpro_framework.ddd.criteria import Condition, Criteria
from sincpro_framework.entrypoints import (
    FastApiGateway,
    RpcGateway,
    client_contracts,
    export_client_contract,
)
from sincpro_framework.entrypoints.entrypoint.decorators import rest, rpc
from sincpro_framework.entrypoints.service_client import OperationFailed
from sincpro_framework.entrypoints.service_client.__main__ import main
from sincpro_framework.entrypoints.service_client.generation import client_source
from sincpro_framework.exceptions import (
    ClientError,
    FailureKind,
    OutcomeUnknownError,
    ProgrammingError,
    ServiceUnavailableError,
)
from sincpro_framework.infrastructure.http_client import HttpClient
from sincpro_framework.infrastructure.retry import Retry


class Currency(StrEnum):
    BOLIVIANO = "BOB"
    DOLLAR = "US dollar"


class Line(DataTransferObject):
    product: str
    price: Decimal
    parts: list["Line"] = []


class ByCard(DataTransferObject):
    kind: Literal["card"] = "card"
    number: str


class ByTransfer(DataTransferObject):
    kind: Literal["transfer"] = "transfer"
    bank: str


class CommandIssueInvoice(DataTransferObject):
    """Issue an invoice: "final" once it is numbered"""

    customer: str
    lines: list[Line]
    due: date
    currency: Currency = Currency.BOLIVIANO
    paid_by: ByCard | ByTransfer = Field(discriminator="kind")
    sender: str = Field(default="", alias="from")
    copies: int = 1


class ResponseInvoice(DataTransferObject):
    number: str
    total: Decimal
    issued_at: datetime
    received: dict[str, Any]
    correlation_id: str


class QueryFindInvoices(ReadOnly):
    customer: str
    tags: list[str] = []
    paid: bool = False
    limit: int = 80


class ResponseFound(DataTransferObject):
    received: dict[str, Any]
    truncated: bool = False


class CommandVoidInvoice(DataTransferObject):
    number: str
    reason: str = "none given"


class CommandAudit(DataTransferObject):
    year: int


class InvoiceNotFound(ClientError):
    failure_kind = FailureKind.NOT_FOUND


@dataclass(kw_only=True)
class Customer(Entity):
    name: str = ""


class ResponseCustomers(ResponsePaginatedQuery):
    customers: list[Customer]


class QueryListCustomers(Search[Customer, ResponseCustomers]):
    pass


def billing_service() -> UseFramework:
    billing = UseFramework("billing", log_after_execution=False)
    billing.add_dependency(
        "repository", MemoryRepository().add(Customer(name="Ana"), Customer(name="Luis"))
    )

    @billing.feature(CommandIssueInvoice)
    @rest.post("/invoices")
    class IssueInvoice(Feature):
        def execute(self, dto: CommandIssueInvoice) -> ResponseInvoice:
            return ResponseInvoice(
                number="F-1",
                total=sum((line.price for line in dto.lines), Decimal(0)),
                issued_at=datetime(2026, 12, 21, 10),
                received=dto.model_dump(mode="json"),
                correlation_id=use_context().get("correlation_id", ""),
            )

    @billing.feature(QueryFindInvoices)
    @rest.get("/customers/{customer}/invoices")
    class FindInvoices(Feature):
        def execute(self, dto: QueryFindInvoices) -> ResponseFound:
            return ResponseFound(received=dto.model_dump(mode="json"))

    @billing.feature(CommandVoidInvoice)
    @rest.delete("/invoices/{number}")
    class VoidInvoice(Feature):
        def execute(self, dto: CommandVoidInvoice) -> None:
            if dto.number != "F-1":
                raise InvoiceNotFound(f"invoice {dto.number} does not exist: {dto.reason}")

    @billing.feature(QueryListCustomers)
    @rest.get("/customers")
    class CustomerReads(EntityReads[Customer]):
        pass

    @billing.feature(CommandAudit)
    @rpc()
    class Audit(Feature):
        def execute(self, dto: CommandAudit) -> None:
            return None

    return billing


@pytest.fixture(scope="module")
def service() -> tuple[FastApiGateway, dict[str, Any]]:
    billing = billing_service()
    gateway = FastApiGateway([billing])
    return gateway, client_contracts([gateway, RpcGateway([billing])])["billing"]


@pytest.fixture(scope="module")
def generated(service, tmp_path_factory) -> ModuleType:
    """The client's module, imported from the file it was written to."""
    path = tmp_path_factory.mktemp("clients") / "billing_client.py"
    path.write_text(client_source(service[1]), encoding="utf-8")
    specification = importlib.util.spec_from_file_location("billing_client", path)
    assert specification is not None and specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    sys.modules["billing_client"] = module
    specification.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def billing(service, generated) -> Iterator[Any]:
    with TestClient(service[0].app()) as http:
        yield generated.BillingClient(http=http)


def an_invoice(generated: ModuleType, **changes: Any) -> Any:
    return generated.CommandIssueInvoice(
        **{
            "customer": "Ana",
            "lines": [generated.Line(product="A", price=Decimal("0.10"))],
            "due": date(2027, 1, 31),
            "paid_by": generated.ByTransfer(kind="transfer", bank="BNB"),
            **changes,
        }
    )


def test_a_command_arrives_as_it_was_set_and_its_answer_comes_back_typed(billing, generated):
    part = generated.Line(product="B", price=Decimal("0.20"))
    line = generated.Line(product="A", price=Decimal("0.10"), parts=[part])

    issued = billing.issue_invoice(
        an_invoice(
            generated,
            lines=[line],
            currency=generated.Currency.US_DOLLAR,
            from_="María",
        )
    )

    assert isinstance(issued, generated.ResponseInvoice)
    assert (issued.number, issued.total) == ("F-1", Decimal("0.10"))
    assert str(issued.total) == "0.10"
    assert issued.issued_at == datetime(2026, 12, 21, 10)
    assert issued.received["lines"][0]["parts"][0]["product"] == "B"
    assert issued.received["currency"] == "US dollar"
    assert issued.received["paid_by"] == {"kind": "transfer", "bank": "BNB"}
    assert issued.received["sender"] == "María"
    assert issued.received["copies"] == 1


def test_what_the_caller_left_out_is_not_sent(service, generated):
    sent: list[bytes] = []

    def answering(request: httpx.Request) -> httpx.Response:
        sent.append(request.content)
        return httpx.Response(204)

    http = httpx.Client(transport=httpx.MockTransport(answering))
    generated.BillingClient("http://billing", http=http).issue_invoice(an_invoice(generated))

    assert b"copies" not in sent[0]
    assert b"currency" not in sent[0]


def test_a_default_is_said_and_what_tells_a_union_apart_never_left_out(generated):
    """An answer always carries `truncated`, so its schema requires it: the class still says the
    default. `kind` is a constant the caller writes: only what was set travels."""
    assert generated.ResponseFound(received={}).truncated is False
    with pytest.raises(ValidationError, match="kind"):
        generated.ByCard(number="4111")


def test_a_read_carries_its_fields_in_the_url(billing, generated):
    found = billing.find_invoices(
        generated.QueryFindInvoices(customer="Ana & Luís?", tags=["a,b", "ñ"], paid=True)
    )

    assert found.received == {
        "customer": "Ana & Luís?",
        "tags": ["a,b", "ñ"],
        "paid": True,
        "limit": 80,
    }


def test_a_search_takes_the_frameworks_own_criteria(billing, generated):
    criteria = Criteria(selection=Condition(field="name", value="Luis"))

    answer = billing.list_customers(generated.QueryListCustomers(criteria=criteria))

    assert [one.name for one in answer.customers] == ["Luis"]


def test_an_operation_that_answers_nothing_answers_none(billing, generated):
    assert billing.void_invoice(generated.CommandVoidInvoice(number="F-1")) is None


def test_a_failure_says_what_the_service_said_of_it(billing, generated):
    with pytest.raises(OperationFailed, match="invoice F-9 does not exist: typo") as failed:
        billing.void_invoice(generated.CommandVoidInvoice(number="F-9", reason="typo"))

    problem = failed.value.problem
    assert failed.value.operation == "billing.CommandVoidInvoice"
    assert (problem.kind, problem.status) == (FailureKind.NOT_FOUND, 404)
    assert problem.reason == "INVOICE_NOT_FOUND"


def test_a_field_the_service_refuses_is_named(billing, generated):
    with pytest.raises(OperationFailed) as failed:
        billing.find_invoices(
            generated.QueryFindInvoices.model_construct(customer="Ana", limit="many")
        )

    assert [one.pointer for one in failed.value.problem.errors] == ["#/limit"]


def test_a_failure_of_something_on_the_way_is_told_by_its_status(generated):
    http = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(503, text="<h1>busy</h1>"))
    )
    with pytest.raises(OperationFailed, match="HTTP_503: <h1>busy</h1>") as failed:
        generated.BillingClient("http://billing", http=http).void_invoice(
            generated.CommandVoidInvoice(number="F-1")
        )
    assert failed.value.problem.kind is FailureKind.UNAVAILABLE


@pytest.mark.parametrize(
    ("raised", "said"),
    [
        (httpx.ConnectError("refused"), ServiceUnavailableError),
        (httpx.ReadTimeout("slow"), OutcomeUnknownError),
        (httpx.RemoteProtocolError("closed"), OutcomeUnknownError),
    ],
)
def test_a_call_that_did_not_run_is_told_from_one_that_may_have(generated, raised, said):
    def failing(request: httpx.Request) -> httpx.Response:
        raise raised

    http = httpx.Client(transport=httpx.MockTransport(failing))
    with pytest.raises(said):
        generated.BillingClient("http://billing", http=http).void_invoice(
            generated.CommandVoidInvoice(number="F-1")
        )


def test_over_an_http_client_a_read_is_sent_again_and_a_write_is_not(generated):
    """`HttpClient(raises_for_status=False)` as its `http`: the retries are the client's, and what
    the service said of a failure is still read."""
    received: list[str] = []

    def busy(request: httpx.Request) -> httpx.Response:
        received.append(request.method)
        problem = problem_of(ServiceUnavailableError("the month is being closed"))
        return httpx.Response(503, json=problem.model_dump(mode="json"))

    client = generated.BillingClient(
        "http://billing",
        http=HttpClient(
            "billing",
            retry=Retry(attempts=2, max_wait=timedelta(milliseconds=1)),
            raises_for_status=False,
            transport=httpx.MockTransport(busy),
        ),
    )

    with pytest.raises(OperationFailed) as read:
        client.find_invoices(generated.QueryFindInvoices(customer="Ana"))
    assert read.value.problem.reason == "UNAVAILABLE"  # read from it, not from its status
    assert received == ["GET", "GET"]

    received.clear()
    with pytest.raises(OperationFailed):
        client.issue_invoice(an_invoice(generated))
    assert received == ["POST"]


def test_a_call_carries_the_flow_it_is_made_in_and_its_own_headers_win(billing, generated):
    with use_context().scoped({"correlation_id": "the-flow"}):
        in_the_flow = billing.issue_invoice(an_invoice(generated))
        named = billing.issue_invoice(
            an_invoice(generated), {"X-Correlation-Id": "registering-ana"}
        )

    assert in_the_flow.correlation_id == "the-flow"
    assert named.correlation_id == "registering-ana"


def test_a_contract_says_which_of_its_numbers_are_decimals(service):
    """Of a Command, of what it nests and of an answer alike — a `float | str` is not one."""
    operation = service[1]["operations"]["billing.CommandIssueInvoice"]
    amount = [{"type": "number"}, {"type": "string", "format": "decimal"}]

    assert operation["output"]["properties"]["total"]["anyOf"] == amount
    assert service[1]["$defs"]["Line"]["properties"]["price"]["anyOf"] == amount


def test_an_operation_with_no_rest_route_is_named_and_has_no_method(generated):
    assert not hasattr(generated.BillingClient, "audit")
    assert "Not on REST, so not here: billing.CommandAudit" in (generated.__doc__ or "")


def test_a_context_with_nothing_on_rest_is_refused_naming_its_wires():
    contract = client_contracts(RpcGateway([billing_service()]))["billing"]

    with pytest.raises(ProgrammingError, match="nothing over REST.*has rpc"):
        client_source(contract)


def test_the_command_writes_the_client_and_checks_it_is_current(service, tmp_path, capsys):
    gateway, _ = service
    contract = str(export_client_contract(gateway, tmp_path)["billing"])
    clients = str(tmp_path / "clients")

    assert main([contract, "--out", clients, "--check"]) == 1
    assert main([contract, "--out", clients]) == 0
    first = (tmp_path / "clients" / "billing_client.py").read_bytes()
    assert main([contract, "--out", clients]) == 0
    assert (tmp_path / "clients" / "billing_client.py").read_bytes() == first
    assert main([contract, "--out", clients, "--check"]) == 0
    assert "billing.contract.json" in capsys.readouterr().out


def test_the_generated_module_type_checks(generated):
    checked = subprocess.run(
        [sys.executable, "-m", "pyright", str(generated.__file__)],
        capture_output=True,
        text=True,
    )
    assert checked.returncode == 0, checked.stdout


def test_nothing_of_the_framework_imports_the_client():
    code = (
        "import sys, sincpro_framework.entrypoints;"
        "print('sincpro_framework.entrypoints.service_client' in sys.modules)"
    )
    ran = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert ran.stdout.strip().endswith("False"), ran.stderr
