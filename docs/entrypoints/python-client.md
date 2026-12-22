# A Python client of a service

`python -m sincpro_framework.service_client` reads the contract a service exports and writes one
Python module per bounded context: its Commands and answers as typed DTOs, and a client with one
method per operation the service publishes over REST. An end-to-end test, a script or another
service calls the API with it as any client does, over HTTP, with nothing copied by hand.

## Generate it

```sh
python -m sincpro_framework.entrypoints export-client-contract my_service.http:gateways contracts
python -m sincpro_framework.service_client contracts/billing.contract.json --out clients
```

The second command writes `clients/billing_client.py`. The same contract writes the same bytes, and
nobody edits the file. In CI, `--check` writes nothing and fails when a client is not the one its
contract writes:

```sh
python -m sincpro_framework.service_client contracts/*.contract.json --out clients --check
```

Calling needs `httpx`; generating does not.

## Call the service

```python
from clients.billing_client import BillingClient, CommandOpenAccount

billing = BillingClient("https://billing.qa.example.bo", {"authorization": f"Bearer {token}"})
opened = billing.open_account(CommandOpenAccount(member_name="Ana"))
opened.account_id                                       # ResponseOpenAccount
```

| You need | You write |
|---|---|
| Headers of every call | `BillingClient(url, headers)` |
| Headers of one call: a correlation, an idempotency key | `billing.open_account(command, {"x-correlation-id": "registering-ana"})` |
| A timeout, certificates, an authentication flow | `BillingClient(url, http=httpx.Client(timeout=5, auth=…))` |
| The app in this process, with no server | `BillingClient(http=TestClient(app))` |

A method is the Command's name without its role: `CommandOpenAccount` is `open_account`,
`QueryListMembers` is `list_members`. A field whose name Python or the DTO already uses takes an
underscore (`from` is `from_`) and travels by its own name.

An operation the contract gives a place of its own is a method of that group, and takes its arguments
by name instead of its Command: `payments.seeds.a_payment_waiting(member_name="Juan")`. The contract of
a [testing proxy](../application_components/flow-records.md#a-test-in-another-process-testingproxy)
places every operation.

`BillingClient.contract_version` is the version of the contract the client was written from.

**Only what the caller set is sent.** A field left out takes the default of the service that runs.
The generated class shows that default when it is a plain value, and `None` otherwise.

**A call carries the flow it is made in**: correlation, cause, tenant and trace, as every wire of the
framework does. The client's own headers win over it, and the call's win over both.

## When it fails

| What happened | Raised |
|---|---|
| The service answered a failure | `OperationFailed`: its `problem` has the `kind`, the stable `reason`, `errors` by field, `next_step` |
| It was not reached, so nothing ran | `ServiceUnavailableError` |
| It was sent and no answer came: it may have run | `OutcomeUnknownError` |

```python
with pytest.raises(OperationFailed) as failed:
    billing.void_invoice(CommandVoidInvoice(number="F-9"))
assert failed.value.problem.reason == "INVOICE_NOT_FOUND"
```

Nothing is retried. A failure of the service called is not one of the use case that called it: it
answers its own caller as an internal failure unless the use case translates it.

## In an end-to-end test

The client drives the service as any other caller, and the test names the flow it reads back:

```python
registered = members.register_member(
    CommandRegisterMember(name="Ana"), {"x-correlation-id": "registering-ana"}
)
flow = RemoteTestEnvironment(MEMBERS_TESTING_URL).flow("registering-ana")
assert flow.denied == []
```

See [Flow records](../application_components/flow-records.md) and the client of a
[test environment](../application_components/test-environment.md#tests-in-another-process-or-language).

## What it does not do

- It reaches what REST publishes. An operation on another wire only is named in the module's header.
  To call a bounded context host to host, use a [remote context](remote-contexts.md).
- An export answers its bytes, held whole; a stream of [changes](changes.md) has no method.
- It is not asynchronous, and it writes no class for domain events.
- A route takes a path value with a `/` in it only if the service declares it so.
- A contract exported by a framework that does not mark decimals gives them as `float | str`.

[Generator](../../sincpro_framework/service_client/generation.py) ·
[Client](../../sincpro_framework/service_client/client.py) ·
[Tests](../../tests/service_client/test_generated_client.py) ·
[Client contract](contracts.md)
