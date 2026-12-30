# Public catalogs and generated clients

A **client contract** is one JSON document per bounded context that says what a client may call:
each operation's identity, its input and answer models, and how each wire reaches it (the REST
method and path, the JSON-RPC method, the gRPC method). It is exported from the gateways that are
actually deployed, so the TypeScript client, the mobile app and an AI integration are generated
from the same surface the server serves.

## The problem: the client and the server drift apart

The web team copies the invoice DTO into TypeScript by hand. Billing renames a field; the web app
keeps sending the old name and nobody notices until an invoice is issued with an empty customer.
A second gateway publishes the same operation over JSON-RPC under another name, and the mobile app
uses that one. A Python class rename changes nothing for Python callers, but breaks every stored
message and every client that used the old name.

## The engineering concept

- **Published Language** (Evans, *Domain-Driven Design*, context mapping): a bounded context
  publishes a well-documented shared language for its consumers instead of exposing its model.
- **Contract-first descriptions** of each wire: [OpenAPI 3.1](https://spec.openapis.org/oas/v3.1.0)
  for HTTP, [AsyncAPI 3.0](https://www.asyncapi.com/docs/reference/specification/v3.0.0) for
  channels, [OpenRPC](https://spec.open-rpc.org/) for JSON-RPC, protobuf + reflection for gRPC.
- **Tolerant Reader** ([Fowler](https://martinfowler.com/bliki/TolerantReader.html)) and
  **Consumer-Driven Contracts** ([Fowler](https://martinfowler.com/articles/consumerDrivenContracts.html)):
  a consumer reads only what it needs and ignores the rest, so providers evolve without
  coordinated releases.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| Hand-written client types | Copy the server's models | Drifts on the first rename |
| One spec per wire (OpenAPI, OpenRPC, proto) | Generate a client per wire | Accurate per wire; one operation appears under several unrelated names |
| Pact consumer-driven tests | Consumers publish expectations the provider verifies | Catches breaks before deploy; needs a broker and per-consumer suites |
| GraphQL schema | One typed schema for every client | One wire only; not for queues or gRPC |

## How Sincpro does it, and why

- **One operation, one identity, every wire.** An operation is identified as
  `bounded_context.DTOClass` (`billing.CommandIssueInvoice`); a domain event by its `name`
  (`billing.v1.invoice_issued`). The contract lists operations by that identity and each wire's
  binding under it, so a client knows that `POST /billing/invoices` and the JSON-RPC method
  `billing.issue_invoice` are the same operation.
- **Exported from the deployed gateways.** The export reads the gateways with their groups,
  aliases, `include`/`exclude` and exposure rules, so the contract never lists an operation the
  service does not publish. Operations marked `@internal` are left out.
- **Models written once.** Every input and answer model appears once under `$defs` and is
  referenced from each operation, with the metamodel's field facts (operators a field accepts,
  `ValueObject` rules) for building forms offline. The OpenAPI and OpenRPC documents do the same
  under `components.schemas`, so what a hundred routes share is written once and every pointer
  leads to it.
- **One name, one class.** A class is known by its name inside its bounded context, and a contract
  holds one context. An OpenAPI or OpenRPC document joins every context a service publishes, and two
  of them may name a class alike: `accounts` has the `Session` of who is signed in, `courses` the
  `Session` of a day's class. The first one published is `Session`, the other one
  `courses.Session`, and whatever speaks of either points at its own. Two classes of one name in one
  answer, the lines of a sale and the lines of its delivery, are told apart by their modules:
  `sales__domain__Line`, `stock__domain__Line`. So are, in a [FastAPI](fastapi.md) application, the
  ones its routes receive or answer.
- **The same contract before and after the first request.** What the database keeps of each
  entity and the fields the installed modules add ([extensions](../core/persistence/extensions.md))
  are asked for when the contract is written. An export runs in a process that reads nothing, and
  writes what the running service publishes, whatever records it read or documents it wrote
  before.
- **An event as its class declares it.** Each field of a domain event is published with the type
  its class gives it; the operators it offers are the ones the table of its context answers, so a
  field that rides in the event's payload is shown and never filtered by.
- **Versions fit, they are not compared.** A DTO ignores unknown fields and fills defaults, so a
  client one version ahead or behind keeps working; only a DTO that does not fit (a missing
  required field, a wrong type) fails. Deployments of different versions keep talking.
- **A fingerprint.** `version` is a hash of the whole document; a CI step that diffs it sees any
  change to the published surface. Each model has its own under `x-sincpro.version`, which a
  reading of the entity answers as `model_version`: a module that adds a field to `Invoice`
  changes it, and a client holding the earlier model knows it has to read it again.

```mermaid
flowchart LR
    Bus["UseFramework billing"] --> Rest["FastApiGateway"]
    Bus --> Rpc["RpcGateway"]
    Rest --> Export["client_contracts([rest, rpc])"]
    Rpc --> Export
    Export --> Doc["billing.contract.json<br/>operations · models · bindings"]
    Doc --> TS["TypeScript client"]
    Doc --> Python["Python client"]
    Doc --> Mobile["mobile app"]
```

<a id="export"></a>

## Export the surface that will be deployed

From a Makefile or CI step, point the command at the module attribute holding the gateways:

```sh
python -m sincpro_framework.entrypoints export-client-contract --events my_service.entrypoints.http:gateways ./contracts
```

Each context is written to `<out_dir>/<alias>.contract.json`; `--events` adds its domain events.

## Executable example

One Feature published over REST and JSON-RPC; the contract names it once and lists both bindings.

```python
from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.entrypoints import FastApiGateway, RpcGateway
from sincpro_framework.entrypoints.entrypoint.decorators import rest, rpc
from sincpro_framework.entrypoints.services.client_contract import client_contracts


class CommandIssueInvoice(DataTransferObject):
    customer: str
    amount: int


class ResponseInvoice(DataTransferObject):
    number: str


billing = UseFramework("billing", log_after_execution=False)


@billing.feature(CommandIssueInvoice)
@rest.post("/invoices")
@rpc()
class IssueInvoice(Feature):
    def execute(self, dto: CommandIssueInvoice) -> ResponseInvoice:
        return ResponseInvoice(number="F-1")


contract = client_contracts([FastApiGateway([billing]), RpcGateway([billing])])["billing"]
assert list(contract["operations"]) == ["billing.CommandIssueInvoice"]
assert contract["bindings"]["rest"]["billing.CommandIssueInvoice"]["path"] == "/billing/invoices"
assert contract["bindings"]["rpc"]["billing.CommandIssueInvoice"]["method"] == "billing.issue_invoice"
assert contract["version"]
```

A newer client sends a field this server does not know; the DTO still fits:

```python
newer = CommandIssueInvoice.model_validate(
    {"customer": "ACME", "amount": 60, "purchase_order": "PO-7"}
)
assert newer == CommandIssueInvoice(customer="ACME", amount=60)
```

## Reference

| Name | What it does |
|---|---|
| `client_contracts(gateways, events=False)` | Each context's contract, by alias (`sincpro_framework.entrypoints.services.client_contract`) |
| `export_client_contract(gateways, out_dir, events=False)` | Writes `<alias>.contract.json` files; answers their paths |
| `python -m sincpro_framework.entrypoints export-client-contract <module:gateways> <out_dir> [--events]` | The same from the command line |
| `python -m sincpro_framework.entrypoints map <module:targets>` | Where each operation runs and what each context hears ([deployment](deployment.md#map-the-service)) |
| Contract keys | `bounded_context`, `alias`, `format`, `version`, `operations`, `models`, `bindings`, `$defs`, and `events` when asked |

<a id="identity"></a>

## Preserve message identity across a refactor

A Python class identifies an operation to the dispatcher; a deployed client or stored delivery
sees the published identity, binding and schema. Renaming a DTO class changes
`bounded_context.Class`; renaming a route or an event `name` changes what clients and stored
messages carry. Export the contract and compare it before deploying a rename. An event's `name`
is its wire identity: keep it stable across class renames, and version it (`.v2.`) when its
meaning changes. For broker delivery, the occurrence id stays the same across attempts
([queue envelope](queue.md#identify-and-complete-a-delivery)).

## What it does not do

- It does not compare versions or refuse an older client; only a DTO that does not fit fails.
- The export writes no client. The [Python client](python-client.md) and the TypeScript package are
  generated from the file.
- It does not publish operations the gateways do not expose, nor `@internal` ones.
- Entity tags group operations by entity for a client's cache; they do not say every entity an
  operation writes.

[Exporter implementation](../../sincpro_framework/entrypoints/services/client_contract.py) ·
[Contract tests](../../tests/entrypoints/test_client_contract.py) ·
[Domain metamodel](../core/domain.md#metamodel)
