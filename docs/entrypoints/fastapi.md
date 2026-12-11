# Publish REST operations with FastAPI

Register the Feature once on the context and add its REST binding. Compose the gateway in the HTTP entrypoint. With the resource profile, publish declared resource bindings. Select the RPC profile deliberately if the host exposes the catalog as procedures over HTTP.

The gateway owns request parsing, validation, HTTP response rendering and OpenAPI. The identity provider and operation policy determine what the caller may invoke. A hand-written endpoint can use the same application call path when the wire body needs custom conversion.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### Two profiles

```python
from fastapi.testclient import TestClient

from sincpro_framework import DataTransferObject, Feature, ReadOnly, UseFramework
from sincpro_framework.entrypoints import FastApiGateway
from sincpro_framework.entrypoints.entrypoint.decorators import rest


class QueryCashBalance(ReadOnly):          # a read with no criteria: it says so by its base
    account_id: str


class ResponseCashBalance(DataTransferObject):
    account_id: str
    balance: int


treasury = UseFramework("treasury", log_after_execution=False)


@treasury.feature(QueryCashBalance)
@rest.get("/balances/{account_id}")
class CashBalance(Feature):
    def execute(self, dto: QueryCashBalance) -> ResponseCashBalance:
        return ResponseCashBalance(account_id=dto.account_id, balance=1150)


balances = TestClient(FastApiGateway([treasury]).app())
assert balances.get("/treasury/balances/A-1").json() == {"account_id": "A-1", "balance": 1150}
```

```python
import json

from fastapi import APIRouter, Depends, FastAPI
from fastapi.testclient import TestClient

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.auth import AccessControl, Identity, Permission
from sincpro_framework.auth.server import StaticProvider
from sincpro_framework.ddd import exceptions as ddd_exceptions
from sincpro_framework import exceptions
from sincpro_framework.ddd.query import Query
from sincpro_framework.entrypoints.entrypoint.decorators import rest
from sincpro_framework.entrypoints.adapters.fastapi import (
    BusCall,
    bus_call,
    install_problem_handlers,
    operation_extra,
    problem_responses,
)
from sincpro_framework.entrypoints import FastApiGateway


class BillingPermission(Permission):
    ISSUE = "billing.invoice.issue"


class CommandIssueInvoice(DataTransferObject):
    total: int


class Issued(DataTransferObject):
    number: str


class QueryInvoice(Query):
    invoice_id: str


class Invoice(DataTransferObject):
    invoice_id: str
    status: str = "issued"


class CommandCancelInvoice(DataTransferObject):
    invoice_id: str
    why: str


class CommandRemoveInvoice(DataTransferObject):
    invoice_id: str


class InvoiceNotFound(ddd_exceptions.DomainError):
    failure_kind = exceptions.FailureKind.NOT_FOUND


auth = AccessControl[BillingPermission](
    providers=[
        StaticProvider(
            {"t-1": Identity.user("user:1", permissions={BillingPermission.ISSUE})}
        )
    ]
)
billing = UseFramework("billing", log_after_execution=False)


@billing.feature(CommandIssueInvoice)
@auth.requires(BillingPermission.ISSUE)
@rest.post("/invoices", status=201, location="/invoices/{number}")
class IssueInvoice(Feature):
    """Issue an invoice."""

    def execute(self, dto: CommandIssueInvoice) -> Issued:
        return Issued(number=f"F-{dto.total}")


@billing.feature(QueryInvoice)
@rest.get("/invoices/{invoice_id}")                   # declares nothing: open to anyone
class GetInvoice(Feature):
    def execute(self, dto: QueryInvoice) -> Invoice:
        if dto.invoice_id == "F-404":
            raise InvoiceNotFound(f"invoice {dto.invoice_id} does not exist")
        return Invoice(invoice_id=dto.invoice_id)


@billing.feature(CommandCancelInvoice)
@auth.requires(BillingPermission.ISSUE)
@rest.post("/invoices/{invoice_id}/cancel")
class CancelInvoice(Feature):
    def execute(self, dto: CommandCancelInvoice) -> Invoice:
        return Invoice(invoice_id=dto.invoice_id, status=f"cancelled: {dto.why}")


@billing.feature(CommandRemoveInvoice)
@auth.requires(BillingPermission.ISSUE)
@rest.delete("/invoices/{invoice_id}")
class RemoveInvoice(Feature):
    def execute(self, dto: CommandRemoveInvoice) -> None:
        return None


auth.on(billing)

api = FastApiGateway([billing], title="Billing API")
api.group(billing, version="v1")  # /v1/billing/...
client = TestClient(api.app())
token = {"authorization": "Bearer t-1"}

created = client.post("/v1/billing/invoices", json={"total": 10}, headers=token)
assert created.status_code == 201
assert created.headers["location"] == "/v1/billing/invoices/F-10"

assert client.get("/v1/billing/invoices/F-10").json() == {
    "invoice_id": "F-10",
    "status": "issued",
}
cancelled = client.post(
    "/v1/billing/invoices/F-10/cancel", json={"why": "duplicate"}, headers=token
)
assert cancelled.json()["status"] == "cancelled: duplicate"

removed = client.delete("/v1/billing/invoices/F-10", headers=token)
assert (removed.status_code, removed.content) == (204, b"")
```

### Failures are problems

```python
missing = client.get("/v1/billing/invoices/F-404")
assert missing.status_code == 404
assert missing.headers["content-type"] == "application/problem+json"
problem = missing.json()
assert (problem["kind"], problem["reason"]) == ("not_found", "INVOICE_NOT_FOUND")

refused = client.post("/v1/billing/invoices", json={"total": 1})
assert refused.status_code == 401 and "www-authenticate" in refused.headers

invalid = client.post("/v1/billing/invoices", json={"total": "ten"}, headers=token)
assert invalid.json()["errors"][0]["pointer"] == "#/total"
```

### Full control

```python
app = FastAPI(separate_input_output_schemas=False)
install_problem_handlers(app)
app.include_router(api.router(billing, exclude=[CommandIssueInvoice]))
mine = APIRouter(prefix="/v1/billing")


@mine.post(
    "/invoices",
    status_code=201,
    operation_id="CommandIssueInvoice",
    responses=problem_responses(billing, CommandIssueInvoice),
    openapi_extra=operation_extra(billing, CommandIssueInvoice),
)
async def issue(cmd: CommandIssueInvoice, call: BusCall = Depends(bus_call(billing))) -> Issued:
    return await call(cmd)


app.include_router(mine)
assert api.verify(app) == []

hand_written = TestClient(app)
assert hand_written.post("/v1/billing/invoices", json={"total": 3}, headers=token).json() == {
    "number": "F-3"
}
assert hand_written.post("/v1/billing/invoices", json={"total": 3}).status_code == 401

document = app.openapi()
issue_doc = document["paths"]["/v1/billing/invoices"]["post"]
assert issue_doc["x-sincpro-requires"] == ["billing.invoice.issue"]
assert document["components"]["securitySchemes"] == {
    "static": {"type": "http", "scheme": "bearer"}
}
print(json.dumps(issue_doc["responses"]["401"]))
```

### A DTO that cannot travel as JSON

```python
import base64
import binascii


class CommandMeasureDocument(DataTransferObject):
    content: bytes


class Measured(DataTransferObject):
    size_bytes: int


class DocumentUnreadable(ddd_exceptions.DomainError):
    failure_kind = exceptions.FailureKind.INVALID


documents = UseFramework("documents", log_after_execution=False)


@documents.feature(CommandMeasureDocument)
class MeasureDocument(Feature):
    def execute(self, dto: CommandMeasureDocument) -> Measured:
        return Measured(size_bytes=len(dto.content))


class DocumentBody(DataTransferObject):
    """What the client sends — HTTP's shape, never the Command's."""

    content_base64: str


uploads = APIRouter(prefix="/v1/documents", tags=["documents"])


@uploads.post(
    "/measure",
    operation_id="CommandMeasureDocument",
    responses=problem_responses(documents, CommandMeasureDocument),
)
async def measure(body: DocumentBody, call: BusCall = Depends(bus_call(documents))) -> Measured:
    try:
        content = base64.b64decode(body.content_base64, validate=True)
    except binascii.Error as error:
        raise DocumentUnreadable("content_base64 is not valid base64") from error
    return await call(CommandMeasureDocument(content=content))


documents_api = FastApiGateway({"documents": documents})
documents_app = documents_api.app()
documents_app.include_router(uploads)
assert documents_api.verify(documents_app) == []

uploading = TestClient(documents_app)
encoded = base64.b64encode(b"%PDF-1.7").decode()
assert uploading.post("/v1/documents/measure", json={"content_base64": encoded}).json() == {
    "size_bytes": 8
}
unreadable = uploading.post("/v1/documents/measure", json={"content_base64": "@@"})
assert unreadable.status_code == 422
assert unreadable.json()["detail"] == "content_base64 is not valid base64"
```

### Paging: one cursor, sent back as it came

```python
from sincpro_framework.ddd import Criteria, ResponsePaginatedQuery


class QueryMovements(Query):
    account: str


class ResponseMovements(ResponsePaginatedQuery):
    movements: list[int]


ledger = UseFramework("ledger", log_after_execution=False)


@ledger.feature(QueryMovements)
@rest.get("/movements")
class ListMovements(Feature):
    """A page of an account's movements; its cursor is where the next one starts."""

    def execute(self, dto: QueryMovements) -> ResponseMovements:
        start = int(dto.criteria.cursor or 0)
        end = start + dto.criteria.limit
        return ResponseMovements(
            movements=list(range(start, min(end, 7))), cursor=str(end) if end < 7 else None
        )


ledger_client = TestClient(FastApiGateway([ledger]).app())
criteria = json.dumps({"pagination": {"limit": 3}})          # the same on every page

read, cursor = [], None
while True:
    asked = {"account": "1101", "criteria": criteria} | ({"cursor": cursor} if cursor else {})
    page = ledger_client.get("/ledger/movements", params=asked).json()
    read += page["movements"]
    cursor = page["cursor"]
    if cursor is None:
        break
assert read == [0, 1, 2, 3, 4, 5, 6]

query = QueryMovements(account="1101", criteria=Criteria.model_validate({"pagination": {"limit": 3}}))
assert [page.movements for page in query.pages(ledger, ResponseMovements)] == [[0, 1, 2], [3, 4, 5], [6]]
```
