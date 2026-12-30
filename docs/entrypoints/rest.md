# Starlette REST gateway

Use this gateway for services that already run the minimal Starlette integration. It publishes HTTP routes and discovery for the context it serves. New compositions can use the [FastAPI gateway](fastapi.md).

Confirm the route binding, the error representation, the shape of the mounted application and the client contract for the gateway the deployment actually uses.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### The mapping

```python
from starlette.testclient import TestClient

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.ddd.query import Query
from sincpro_framework.entrypoints import RestGateway, internal


class CommandIssueInvoice(DataTransferObject):
    total: int


class Issued(DataTransferObject):
    number: str


class QueryInvoices(Query):
    customer: str | None = None


class Invoices(DataTransferObject):
    customer: str | None
    limit: int


class CommandReconcile(DataTransferObject):
    pass


billing = UseFramework("billing", log_after_execution=False)


@billing.feature(CommandIssueInvoice)
class IssueInvoice(Feature):
    """Issue an invoice."""

    def execute(self, dto: CommandIssueInvoice) -> Issued:
        return Issued(number="F-1")


@billing.feature(QueryInvoices)
class ListInvoices(Feature):
    def execute(self, dto: QueryInvoices) -> Invoices:
        return Invoices(customer=dto.customer, limit=dto.criteria.limit)


@billing.feature(CommandReconcile)
@internal
class Reconcile(Feature):
    def execute(self, dto: CommandReconcile) -> None: ...


rest = RestGateway([billing], prefix="/api/v1", title="Billing API")
client = TestClient(rest.app())

assert client.post("/api/v1/billing/command-issue-invoice", json={"total": 10}).json() == {
    "number": "F-1"
}
listed = client.get(
    "/api/v1/billing/query-invoices",
    params={"customer": "c-1", "criteria": '{"pagination": {"limit": 5}}'},
)
assert listed.json() == {"customer": "c-1", "limit": 5}
assert client.post("/api/v1/billing/command-reconcile").status_code == 404
```

### The document

```python
document = rest.openapi(servers=["https://api.sincpro.com.bo"])
assert document["openapi"] == "3.1.0"
operation = document["paths"]["/api/v1/billing/command-issue-invoice"]["post"]
assert operation["operationId"] == "CommandIssueInvoice"
assert operation["tags"] == ["billing", "features"]
assert "Criteria" in document["components"]["schemas"]  # written once, however many routes take it
```

A schema has the name of its class; when two contexts name a class alike, the second one has its
context before it, `courses.Session`
([one name, one class](contracts.md#how-sincpro-does-it-and-why)).

### A stream of changes

```python
assert RestGateway([billing], changes_path=None).openapi()["paths"].get("/changes") is None
```

### Into an app of the project's

```python
from starlette.applications import Starlette
from starlette.routing import Mount

app = Starlette(routes=[Mount("/public", routes=rest.routes(docs_path=None))])
assert TestClient(app).get("/public/openapi.json").status_code == 200
```

## Proposed work

The proposal would align the shape of problem responses between RestGateway and FastApiGateway. When supporting both adapters, verify the response body through each deployed adapter before sharing error parsing code. [Issue #369](https://github.com/Sincpro-SRL/sincpro_framework/issues/369)
