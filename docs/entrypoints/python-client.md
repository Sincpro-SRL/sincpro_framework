# A Python client of a service

A test, a script or another service calls a service through a Python module written from the contract
that service exports: its Commands and its answers as classes, and a client with a method per operation.
Nothing is copied by hand, and an operation that is gone is an error of the editor before it is one of
production.

## The problem: the second copy of every message

The collections service asks billing for the balance of a customer. Whoever wrote the call copied the
address, the names of the fields and the shape of the answer from a browser. Billing renames
`total` to `amount_due`, and collections reads `None`, which it takes for zero. The end-to-end tests
have their own copy too, so they pass. And when billing answers a 409, the caller sees a line of HTTP
and starts again a charge that had already gone through.

## The engineering concept

- A [Gateway](https://martinfowler.com/eaaCatalog/gateway.html) (Fowler): one object that stands for the
  other system, so nothing else knows how it is reached.
- The client is generated from a published contract, as in
  [OpenAPI Generator](https://openapi-generator.tech/): what is written once cannot disagree with itself.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| Calls written with `httpx` or `requests` | Addresses and dictionaries in the caller | No tool to learn. Every rename is found in production |
| A generator over OpenAPI ([openapi-python-client](https://github.com/openapi-generators/openapi-python-client)) | A package per service | Any service. Knows statuses, and nothing of what a caller should do next |
| A library the service's team publishes | They write the client | Good to use. One more thing to publish, late when nobody has time |
| gRPC stubs | The compiler of protobuf writes them | Typed on both sides. The service has to speak gRPC |

## How Sincpro does it, and why

- **It reads the contract the service exports** ([public catalogs](contracts.md)), which says the entity
  each operation belongs to and which numbers are decimals. The same contract writes the same bytes, so
  a job of CI compares them.
- **One module, no package.** `billing_client.py` is a file of the project that calls: read it, search
  in it, review its changes. Nobody edits it.
- **Only what the caller said is sent.** A field left out takes the default of the service that runs
  today, not the one it had when the client was written.
- **A call carries the flow it is made in.** The correlation, the cause, the tenant and the trace travel
  as on every wire of the framework, so what billing did for collections is one trace.
- **What failed is told apart.** The service refused it, it never arrived, or it was sent and nobody
  knows: three errors, because what to do next is different.

```mermaid
flowchart LR
    Service["billing: its gateways"] -->|export-client-contract| Contract["billing.contract.json"]
    Contract -->|service_client| Module["billing_client.py"]
    Module --> Test["End-to-end tests"]
    Module --> Script["Scripts"]
    Module --> Other["collections, another service"]
    Contract -. "--check in CI" .-> Module
```

## Generate it

```sh
python -m sincpro_framework.entrypoints export-client-contract my_service.http:gateways contracts
python -m sincpro_framework.entrypoints.service_client contracts/billing.contract.json --out clients
```

The second one writes `clients/billing_client.py`. In CI, `--check` writes nothing, and fails when a
client is not the one its contract writes:

```sh
python -m sincpro_framework.entrypoints.service_client contracts/*.contract.json --out clients --check
```

Calling needs `httpx`. Generating does not.

## Executable example

### The service, and its client

```python
import subprocess
import sys
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.context import use_context
from sincpro_framework.entrypoints import FastApiGateway, export_client_contract, rest
from sincpro_framework.exceptions import ClientError, FailureKind


class CommandOpenAccount(DataTransferObject):
    member_name: str
    currency: str = "USD"


class ResponseOpenAccount(DataTransferObject):
    account_id: str
    currency: str
    correlation_id: str


class CommandCloseAccount(DataTransferObject):
    account_id: str


class AccountNotFound(ClientError):
    failure_kind = FailureKind.NOT_FOUND


billing = UseFramework("billing", log_after_execution=False)


@billing.feature(CommandOpenAccount)
@rest.post("/accounts", status=201)
class OpenAccount(Feature):
    """Open the account of a member."""

    def execute(self, dto: CommandOpenAccount) -> ResponseOpenAccount:
        return ResponseOpenAccount(
            account_id=f"A-{dto.member_name}",
            currency=dto.currency,
            correlation_id=str(use_context().get("correlation_id")),
        )


@billing.feature(CommandCloseAccount)
@rest.delete("/accounts/{account_id}")
class CloseAccount(Feature):
    def execute(self, dto: CommandCloseAccount) -> None:
        raise AccountNotFound(f"account {dto.account_id} does not exist")


gateway = FastApiGateway([billing])
clients = Path(tempfile.mkdtemp())
contract = export_client_contract([gateway], clients)["billing"]
subprocess.run(
    [sys.executable, "-m", "sincpro_framework.entrypoints.service_client",
     str(contract), "--out", str(clients)],
    check=True,
    capture_output=True,
)
sys.path.insert(0, str(clients))
```

### Call it

```python
import billing_client

service = billing_client.BillingClient(http=TestClient(gateway.app()))   # or its address
opened = service.open_account(
    billing_client.CommandOpenAccount(member_name="ana"), {"x-correlation-id": "registering-ana"}
)
assert opened == billing_client.ResponseOpenAccount(
    account_id="A-ana", currency="USD", correlation_id="registering-ana"
)
```

### What it raises

```python
from sincpro_framework.entrypoints.service_client import OperationFailed

try:
    service.close_account(billing_client.CommandCloseAccount(account_id="A-9"))
except OperationFailed as failed:
    assert (failed.problem.status, failed.problem.reason) == (404, "ACCOUNT_NOT_FOUND")
    assert failed.problem.next_step == "do_not_retry"
else:
    raise AssertionError("an account that does not exist was closed")
```

## Reference

### The client

| You need | You write |
|---|---|
| The service at its address | `BillingClient("https://billing.qa.example.bo")` |
| Headers of every call | `BillingClient(url, {"authorization": f"Bearer {token}"})` |
| Headers of one call: a correlation, an idempotency key | `billing.open_account(command, {"idempotency-key": "k-1"})` |
| A timeout, certificates, another way to authenticate | `BillingClient(url, http=httpx.Client(timeout=5, auth=…))` |
| To repeat what may be repeated, and a circuit breaker | `BillingClient(url, http=HttpClient("billing", raises_for_status=False))`: [HTTP client](../application_components/reliability/http-client.md) |
| The application in this process, with no server | `BillingClient(http=TestClient(app))` |
| The version of the contract it was written from | `BillingClient.contract_version` |

A method is the name of the Command without its role: `CommandOpenAccount` is `open_account`,
`QueryListMembers` is `list_members`. A field whose name Python or the DTO already uses takes an
underscore (`from` is `from_`) and travels by its own name. The generated class shows the default of a
field when it is a plain value, and `None` otherwise.

The client's own headers win over the ones of the flow, and the ones of the call win over both.

### When it fails

| What happened | Raised | It ran |
|---|---|---|
| The service answered a failure | `OperationFailed`: its `problem` has the `kind`, the stable `reason`, `errors` by field and the `next_step` | As the service says |
| It was not reached | `ServiceUnavailableError` | No |
| It was sent, and no answer came | `OutcomeUnknownError` | Nobody knows: ask before sending it again |

A failure of the service that was called is not one of the use case that called it: it answers its own
caller as an internal failure, unless the use case translates it.

### The commands

| Command | What it does |
|---|---|
| `python -m sincpro_framework.entrypoints.service_client <contract>… --out <folder>` | Writes one module per contract |
| the same with `--check` | Writes nothing, and ends with 1 naming each one that is not current |

## In an end-to-end test

The client drives the service as any other caller, and the test names the flow it reads back. To read
what a request caused inside, use the client of its
[test environment](../application_components/test-environment.md#tests-in-another-process-or-language).

## What it does not do

- **It reaches what REST publishes.** An operation on another wire only is named at the top of the module.
  To call a bounded context from another host as if it were here, use a [remote context](remote-contexts.md).
- **It retries nothing**, unless it is given a client that does.
- **An export answers its bytes, held whole.** A stream of [changes](changes.md) has no method.
- **It is not asynchronous**, and it writes no class for domain events.
- **A `/` in a value of the path** arrives only where the service declares it so.
- **A contract of a framework that does not mark decimals** gives them as `float | str`.

[Generator](../../sincpro_framework/entrypoints/service_client/generation.py) ·
[Client](../../sincpro_framework/entrypoints/service_client/client.py) ·
[Tests](../../tests/entrypoints/service_client/test_generated_client.py) ·
[Client contract](contracts.md)
