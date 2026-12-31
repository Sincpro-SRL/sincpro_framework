# Verify a composed service

A service passes its unit tests and still fails in production at the seams: between replicas,
between a process and its broker, between a caller and the host of a remote context, between a
new server and an old client. This page describes how to prove each seam before release with the
tools the framework ships: the service map, inheritable contract tests, readiness reports and a
set of deployment exercises.

## The problem

Billing composes invoices in SQL, working drafts in Valkey, a broker for `InvoicePaid`, and a
Payments context that a later release moves to its own host. Every Feature has tests against
in-memory stores, and all of them pass.

The first week in production shows what those tests never exercised. A user saves a draft on one
replica and reads nothing on the next request, because the drafts store was process-local. A
payment is captured twice because the client retried after losing the response. An event is
lost when the process stops between the commit and the publish. After the Payments split, a
`Decimal` amount comes back rounded and a domain error arrives as a generic failure, so the
caller retries a refusal.

Each failure lives in a composition decision, not in a Feature. Proving the composition needs
tests that run against the same seams the deployment uses.

## The engineering concepts

- **Integration points are where systems fail.** Michael Nygard's *Release It!* names every
  socket, broker and remote call an integration point and the first source of production
  failures ([Release It!](https://pragprog.com/titles/mnee2/release-it-second-edition/)).
- **Contract tests.** A contract test checks that a double and the real service behave the same
  for the calls the consumer makes ([ContractTest](https://martinfowler.com/bliki/ContractTest.html));
  consumer-driven contracts let each consumer state what it relies on
  ([Consumer-Driven Contracts](https://martinfowler.com/articles/consumerDrivenContracts.html)).
- **Idempotent consumer and transactional outbox.** A message delivered twice must have one
  effect, and a fact committed must be published
  ([Idempotent Consumer](https://microservices.io/patterns/communication-style/idempotent-consumer.html),
  [Transactional Outbox](https://microservices.io/patterns/data/transactional-outbox.html)).
- **Health Check API.** The deployment asks the service whether it can take traffic
  ([Health Check API](https://microservices.io/patterns/observability/health-check-api.html)).

## How the industry solves it, and the alternatives

| Approach | Where it appears | Trade-off |
|---|---|---|
| Consumer-driven contract testing | Pact, Spring Cloud Contract | Each consumer publishes its expectations and the provider verifies them. Needs a broker of contracts and a provider build that replays them. |
| Real dependencies in tests | Testcontainers, docker-compose test stacks | Exercises the real database and broker. Slower, and it proves the adapter, not that the in-memory double used elsewhere behaves the same. |
| Runtime inspection of the composed app | Spring Boot Actuator `mappings` and `beans`, `rails routes` | Shows what a running app wires and publishes. Available only once the app boots with its full configuration. |
| Fault injection | Chaos engineering tools, proxy-based fault injectors | Shows how the deployment behaves when a dependency disappears. Runs against a staged environment, late in the cycle. |

## How Sincpro does it, and why

The framework's central promise is that a bounded context answers the same locally and remotely,
and that an in-memory store or `SyncQueue` behaves like the production adapter for the contract
the application uses. The framework ships that promise as test classes a project inherits, so the
project proves it for its own DTOs, its own errors and its own adapters.

```mermaid
flowchart LR
    Code["Composition root"] --> Map["map: what is published and where it runs"]
    Code --> Contracts["Contract tests: local == hosted, SyncQueue == broker, adapter == port"]
    Code --> Ready["Readiness: each dependency answers in time"]
    Map --> Exercises["Deployment exercises on staging"]
    Contracts --> Exercises
    Ready --> Exercises
    Exercises --> Release["Release with APP_RELEASE"]
```

**Read the composition.** `python -m sincpro_framework.entrypoints map module:targets` prints
every published operation with where it runs, the events each context hears and the process
listeners, without serving anything. A CI step stores it with the release and a reviewer diffs it
between releases. See [read the composed service](../entrypoints/deployment.md#map-the-service).
Its sibling, `architecture module:targets`, prints how each context is built and how the contexts
meet, with the patterns they use and what will hurt ([architecture map](architecture-map.md)).

**Prove local equals remote.** `HostedBoundedContextContract` builds the context twice, serves one copy
over gRPC on loopback and sends every call to both. The answers must be equal and every refusal
must arrive as the same class with the same message. A `Decimal`, `bytes`, a nested DTO and a
domain error either survive the wire or the test names the call that did not.
It is the test to run before a `context_map` entry moves a context out.

**Prove the queue equals the broker.** `QueueContract` publishes an event inside an execution and
checks that every context hearing its name receives it once, with its values intact, and that the
tenant, the correlation and the causation chain arrive with it. The project runs it once against
`SyncQueue` and once against its broker; both must pass.

**Prove each adapter against its port.** `KeyValueStoreContract`, `IdempotencyRecordsContract`,
`NoticeChannelContract`, `ObjectStoreContract` and the other contracts in
`sincpro_framework.test_environment.unit` hold the guarantees each port promises. A project's own Redis,
DynamoDB or S3 adapter inherits the matching contract.

Why test classes and not a checklist: a contract that runs in the project's suite fails on the
commit that breaks it, with the DTO or the adapter named in the message. The checks stay current
because they are the framework's own definition of the guarantee.

## Executable example

The example builds a Payments context with a `Decimal` amount, a `bytes` receipt and a domain
refusal, and proves it answers the same hosted over gRPC. It then proves `SyncQueue` against the
queue contract. The blocks run top to bottom as one module; the hosted-context contract needs the
gRPC extra and only uses loopback.

```python
from decimal import Decimal

from sincpro_framework import DataTransferObject, Feature, BoundedContext
from sincpro_framework.ddd import DomainError
from sincpro_framework.event_driven.adapters.sync_queue import SyncQueue
from sincpro_framework.test_environment.unit import HostedBoundedContextContract, QueueContract


class CreditLimitExceeded(DomainError):
    pass


class CommandAuthorizePayment(DataTransferObject):
    invoice: str
    amount: Decimal
    receipt: bytes


class ResponseAuthorizePayment(DataTransferObject):
    invoice: str
    authorized: Decimal


def build_payments() -> BoundedContext:
    payments = BoundedContext("payments", log_after_execution=False)

    @payments.feature(CommandAuthorizePayment)
    class AuthorizePayment(Feature):
        def execute(self, dto: CommandAuthorizePayment) -> ResponseAuthorizePayment:
            if dto.amount > Decimal("1000.00"):
                raise CreditLimitExceeded(f"{dto.invoice} exceeds the credit limit of 1000.00")
            return ResponseAuthorizePayment(invoice=dto.invoice, authorized=dto.amount)

    return payments
```

In a project the class below lives in the test suite and pytest collects its two test methods.
Here they are called directly.

```python
class PaymentsAnswersTheSameHostedElsewhere(HostedBoundedContextContract):
    def make_context(self) -> BoundedContext:
        return build_payments()

    def calls(self):
        return [
            (
                CommandAuthorizePayment(invoice="F-1", amount=Decimal("10.50"), receipt=b"%PDF"),
                ResponseAuthorizePayment,
            )
        ]

    def refusals(self):
        return [CommandAuthorizePayment(invoice="F-2", amount=Decimal("5000"), receipt=b"")]


payments_contract = PaymentsAnswersTheSameHostedElsewhere()
payments_contract.test_every_call_is_answered_the_same_hosted_elsewhere()
payments_contract.test_every_refusal_is_raised_the_same_hosted_elsewhere()
```

The queue contract asks one thing of the project: open a queue whose messages reach the
subscriber. For `SyncQueue` that is one line; for a broker it is the broker's test harness.

```python
class SyncQueueDeliversLikeABroker(QueueContract):
    def delivered(self, subscriber, publish) -> None:
        publish(SyncQueue(subscriber))


queue_contract = SyncQueueDeliversLikeABroker()
queue_contract.test_an_event_reaches_every_context_that_hears_its_name_as_it_was_sent()
queue_contract.test_the_flow_and_the_execution_chain_arrive_with_the_event()
```

## Exercise the deployment

The contracts prove the framework's seams with doubles and loopback. The exercises below prove
the deployment's own seams on a staged environment, with the production database, broker,
identity provider and ingress. Each row names the evidence to keep with the release.

| Scenario | Exercise | Evidence to keep |
|---|---|---|
| A read is visible only within one company | Use two companies; call list, count, groups and detail by ID, and compare the authorized scope of each | Request identity, selected company, operation result and policy test |
| A payment is retried after a lost response | Run the write twice with the same operation identity and key. Lose the response after commit. | Both responses or the recovery outcome, persisted records, one business effect |
| A process stops after a repository commit | Stop before delivery to the external consumer, restart and run redelivery. Repeat with a lost settlement response. | Persisted fact, publisher attempts and the consumer's effect count |
| Two replicas edit the same working draft | Save with the same expected version on different replicas. Disconnect the shared store before a third write. | One winning version and a distinct store-outage result |
| A context moves to its own host | Pass the hosted-context contract, then switch the `context_map` entry and run representative calls through the public gateway | Contract result, the map before and after, the caller-side `remote` span |
| A dependency becomes unavailable | Remove the database, the broker and the shared store one at a time | `/readyz` turning 503 with the failing check, then 200 on recovery, with no restart |
| An old client calls a new server | Reuse a previously exported contract and run representative calls against the new release | Contract diff and the calls that still fit |

In-memory implementations verify domain rules and failure handling. Locking, settlement and
failover belong to the production database and broker, so those rows run against them. The
access boundary is tested through the same gateway and authentication provider a caller uses.

## Diagnose a missing invoice edit

A user saves an edit, refreshes the form and sees the old values. Start by identifying which
operation supplied the values on refresh. Reading the posted invoice and reading its working
draft answer different questions, and a successful draft save leaves the posted invoice unchanged.

| Observation | What to inspect next |
|---|---|
| The save returned a conflict | Compare the submitted draft version with the current draft returned by the conflict. Two tabs edited the same subject. |
| The save succeeded, but a draft read on another replica finds nothing | Compare the tenant, owner keys and subject on both calls, then the configured drafts store and expiry. Process-local storage does not carry the edit across replicas. |
| The draft is visible, but activation refuses it | Compare the draft's origin version with the current invoice. Another operation committed a change after editing began. |
| The invoice changed, but the client saw a failure | Read the committed business record before repeating the command. Draft cleanup and the HTTP response happen after the business transaction commits, so a failure there leaves the change committed. |

The [draft lifecycle](drafts.md#request-to-activation) locates the responsible operation and the
[store selection rules](../core/context.md#store-selection) trace its backing.

## Reference

| Name | Module | What it proves |
|---|---|---|
| `HostedBoundedContextContract` | `sincpro_framework.test_environment.unit` | A context answers and refuses the same locally and hosted over gRPC. Implement `make_context`, `calls`, and `refusals` when some calls must fail. |
| `QueueContract` | `sincpro_framework.test_environment.unit` | A queue delivers an event once per listening context, intact, with its tenant, correlation and causation. Implement `delivered(subscriber, publish)`. |
| `KeyValueStoreContract`, `IdempotencyRecordsContract`, `NoticeChannelContract`, `ObjectStoreContract` | `sincpro_framework.test_environment.unit` | A store adapter keeps the guarantees of its port. Implement the contract's factory method. |
| `TenantIsolationContract`, `MembershipsContract`, `TenantCatalogContract` | `sincpro_framework.test_environment.unit` | Tenancy adapters keep their isolation and catalog guarantees. |
| `AuthProviderContract`, `GrantStoreContract`, `ApiKeyStoreContract`, `RefreshTokensContract`, `RevocationsContract`, `TokenSourceContract`, `SessionAttributesContract` | `sincpro_framework.test_environment.unit` | Identity adapters keep the guarantees of their ports. |
| `ExtensionContract`, `ComputedFieldsContract` | `sincpro_framework.test_environment.unit` | A module's extension keeps its core's records, and a computed field is the same in Python and in the database. |
| `RecorderContract` | `sincpro_framework.test_environment.unit` | A backend of metrics adds up, counts and loses nothing under threads. |
| `unregistered_dependencies(billing)` | `sincpro_framework.test_environment.unit` | Maps each handler to the dependencies it declares and nobody registered; `{}` when the wiring is whole. |
| `import_cycles(package)`, `layer_violations(package)` | `sincpro_framework.test_environment.unit` | Architecture guards for CI. |
| `python -m sincpro_framework.entrypoints map <module:targets>` | Command | What the composition publishes, where each operation runs, what each context hears. |
| `GET /readyz` | Every HTTP gateway | Each registered dependency answers within its timeout. |

## What it does not do

- The contracts prove the framework's seams for the DTOs and adapters the project hands them.
  They do not replace the deployment exercises against the production database, broker and
  identity provider.
- `HostedBoundedContextContract` serves the host on loopback inside the test process. It proves
  serialization and error transport, not network latency, TLS or the remote host's own
  configuration.
- The map and the readiness report read one process. A topology of several services is verified
  by running both on each of them.

[Contract tests](../../sincpro_framework/test_environment/unit/contracts/) ·
[Hosted-context contract tests](../../tests/remote_execution/test_hosted_bounded_context_contract.py) ·
[Service map](../../sincpro_framework/entrypoints/entrypoint/service_map.py) ·
[Deploy a service](../entrypoints/deployment.md) · [Readiness](../entrypoints/readiness.md) ·
[Context stores](../core/context.md#store-selection) · [Transactions](../core/persistence/transactions.md) ·
[Events](events.md) · [Published contracts](../entrypoints/contracts.md)
