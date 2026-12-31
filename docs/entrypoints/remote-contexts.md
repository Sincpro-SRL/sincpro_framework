# Remote bounded contexts

A bounded context runs in the process that calls it until the deployment says otherwise. One
line of configuration moves it to another service. The code that calls it keeps calling
`billing(command, Response)`, and the call now crosses the network. This page explains what that
move changes, what it keeps, and how to prove both before switching traffic.

## The problem: Billing must leave the monolith

A sales service confirms an order and issues its invoice in the same process. The `billing`
bounded context lives in a package that the sales code imports. Billing now needs its own
release cycle, its own database and its own scaling. The team wants a separate Billing service.

The usual path rewrites every caller. Each `billing(CommandIssueInvoice(...))` becomes an HTTP
client call with a hand-written URL, a JSON body, a status-code check and a mapping from error
bodies back to exceptions. The domain errors that Sales caught by class (`CreditLimitExceeded`)
arrive as a 422 with a string. The tenant, the user and the correlation id stop at the first hop
unless someone copies headers by hand. Two weeks later the hand-written client and the Billing
DTOs disagree on a field, and nobody notices until production.

The opposite mistake hides the network completely. A call that used to raise or answer in
microseconds now has three new outcomes: Billing never received it, Billing is too slow, or
Billing committed the invoice and the answer was lost on the way back. A caller that treats the
third case as "failed, retry" issues the invoice twice.

Sincpro takes a middle position: the face of the call stays the same, and every failure that only
a network produces gets its own name.

## The engineering concept

Moving a module behind a network boundary is the classic distribution decision. Martin Fowler's
[First Law of Distributed Object Design](https://martinfowler.com/articles/distributed-objects-microservices.html)
("don't distribute your objects") and the
[Microservice Premium](https://martinfowler.com/bliki/MicroservicePremium.html) say the same
thing: distribution has a cost, so pay it only when a context has earned its own deployment.
[Monolith First](https://martinfowler.com/bliki/MonolithFirst.html) adds the corollary: start
together and keep the boundaries clean so a later split is cheap. A bounded context behind a bus
is that clean boundary.

When the split happens, the caller talks to a coarse-grained interface designed for the wire:
Fowler's [Remote Facade](https://martinfowler.com/eaaCatalog/remoteFacade.html). In DDD context
mapping (Eric Evans, *Domain-Driven Design*; see the
[DDD Reference](https://www.domainlanguage.com/ddd/reference/)), the owner of the context offers
an **Open Host Service**: one protocol that every consumer uses. The DTOs that both sides install
from the same package are the **Published Language** of that host.

The network itself is not transparent. The
[fallacies of distributed computing](https://en.wikipedia.org/wiki/Fallacies_of_distributed_computing)
("the network is reliable", "latency is zero") and Waldo et al., *A Note on Distributed
Computing* (Sun Microsystems Laboratories, 1994) explain why location transparency must stop at
the failure model. Michael Nygard's [*Release It!*](https://pragprog.com/titles/mnee2/release-it-second-edition/)
adds the stability patterns that every remote call needs: a **timeout** on each call and a
[**circuit breaker**](https://martinfowler.com/bliki/CircuitBreaker.html) that stops calling a
dependency that does not answer. gRPC formalises the timeout as a
[deadline](https://grpc.io/docs/guides/deadlines/) and separates "not reached" from "deadline
exceeded" in its [status codes](https://grpc.io/docs/guides/status-codes/).

## How the industry solves it, and the alternatives

| Approach | How the caller changes | Trade-off |
|---|---|---|
| Hand-written REST client, or one generated from OpenAPI | Every call site becomes an HTTP call; errors become status codes | Works across languages. The domain error classes, the context and the trace are lost unless each client carries them by hand |
| gRPC with `.proto` contracts and generated stubs | The stub has the service's face; deadlines and status codes are built in | Strong contracts. A second schema language beside the Python DTOs, and a code generation step per change |
| [Dapr service invocation](https://docs.dapr.io/developing-applications/building-blocks/service-invocation/service-invocation-overview/) | The caller names an app id; a sidecar resolves the address | Location is configuration. Adds a sidecar per pod and leaves the payload and error mapping to the application |
| Request/response over a broker (NServiceBus, MassTransit) | Contracts ship as a shared assembly; faults carry the exception type | Errors travel with their type. Every call pays a broker round trip, and a synchronous answer is emulated |
| Transparent remote objects (Java RMI, CORBA) | Nothing changes, including the failure model | The approach the fallacies warn about: a lost reply looks like an ordinary exception |

## How Sincpro does it, where it differs, and why

**One type for a bounded context.** A `BoundedContext` named `billing` is either the context itself
or a **reference** to it. A reference has the face of the bus and forwards every call. It is never
built: no Feature is instantiated and no dependency is resolved, so the calling service does not
need Billing's database URL or its signing keys. The decision is read at every call
(`is_reference`), never cached.

**Location is configuration, read per process.** Each deployment names only the contexts it
reaches elsewhere, in its `context_map` or in `SINCPRO_CONTEXT_MAP`. Nothing configured means the
context runs here. A process that serves a context (`serve`, `open_host`, `open_host_routes`) runs
it here even when its own map names another address, so a service never calls itself. In code,
`hosted_by(...)` points a bus at an address for a test, a script or a hand-wired composition root.
This follows Dapr's lesson: the caller names the context, the deployment names the address.

**The contract is the shared package.** Both ends install the same DTOs and handlers. There is no
schema to keep in sync and no version handshake. Two deployments of different versions keep
talking as long as each DTO fits: a field the receiver does not know is ignored, a missing field
with a default takes its default. Only a DTO that does not fit fails (`DTODoesNotFit`, naming each
field). Teams deploy at their own pace.

**Errors arrive as themselves.** The host sends the exception's module, class, `args` and its own
attributes. The caller rebuilds the class without calling its `__init__`, so a
`CreditLimitExceeded` raised in Billing is caught by the same `except CreditLimitExceeded` in
Sales. A class that the caller never imported arrives as `BoundedContextFailed`, which names the remote
class in `kind`. NServiceBus and Temporal treat typed faults the same way.

**The failures of the network have names.** The address carries a deadline (`?timeout=`, 30
seconds by default). The transport classifies what went wrong by whether the host accepted the
call. The gRPC host answers an `sp-accepted` header before it reads the DTO. A lost connection
before that header is `BoundedContextUnavailable`: it did not run, retry later. After that header, or
past the deadline, it is `BoundedContextOutcomeUnknown` or its subclass `BoundedContextTimeout`: it may have
run, so verify or retry with an idempotency key. Every wire answers these kinds with its own code:
REST 503 and 504, gRPC `UNAVAILABLE` and `DEADLINE_EXCEEDED`.

**The flow crosses with the call.** The caller hands on its context: the tenant, the user, every
key the project put there, plus `causation_id` set to the calling execution and the flow's
`correlation_id`. Context values travel as JSON values, and the framework filters none of them.
The trace travels as W3C `traceparent`. Who the call acts for travels as credentials that the
host's `AccessControl` verifies, never as a claim inside the context.

**The call is a span on the caller's side too.** Each forwarded call opens a span with
`sincpro.layer="remote"` and `sincpro.hosted_at`. It is the parent of the host's span, so a trace
shows the wait on the caller even when the host never answered. The span takes the outcome's
judgement: a domain error from Billing is an answer, not a fault.

**A remote call is not part of the local unit of work.** In one process, Billing's write would
join the unit that Sales opened and roll back with it. Across services, Billing commits on its
own. The reference logs a warning the first time each DTO is sent from inside a unit of work.
For a write that must follow the local commit, record a domain event and publish it on commit
(see [events](../application_components/events.md)).

**System calls stay home unless the project says otherwise.** A call made with `as_system(reason)`
in Sales carries no system authority to Billing by default (`SystemCalls.STAY`, warned once).
`ServiceTokenProvider(..., system=SystemCalls.CROSS)` issues a token for the system with its
reason, and the peer admits it as this process would. Both are valid; the project chooses at its
trust boundary ([authentication](../application_components/identity/README.md)).

**Two doors, never one by accident.** The Open Host (`/sincpro.Contexts/Execute`) is the internal
door: the project's own services reaching a whole context. A public `GrpcGateway` publishes only
its declared surface and never answers the internal door. A deployment that wants both on one
port mounts the Open Host on its server explicitly (`open_host([billing]).mount(server)`).

## Follow one call

```mermaid
sequenceDiagram
    participant S as Sales ApplicationService
    participant R as billing reference (Sales process)
    participant H as Open Host (Billing process)
    participant B as billing bus (Billing process)
    S->>R: billing(CommandIssueInvoice, ResponseIssueInvoice)
    Note over R: span sincpro.layer=remote<br/>warns once inside a unit of work
    R->>R: circuit breaker admits the call (when on)
    R->>H: /sincpro.Contexts/Execute: DTO identity, values, handed-on context, traceparent, credentials
    H-->>R: sp-accepted
    H->>B: DTO rebuilt by its identity, inside the caller's trace and context
    B-->>H: ResponseIssueInvoice or a raised exception
    H-->>R: answer payload, or error module, class and details
    R-->>S: ResponseIssueInvoice, or the same exception class
    Note over R,S: no reply before sp-accepted: BoundedContextUnavailable<br/>after it, or past the deadline: BoundedContextOutcomeUnknown / BoundedContextTimeout
```

## Executable example: Billing hosted by another service

The example hosts Billing on this process's gRPC threads over loopback, as
`HostedBoundedContextContract` does. A second `billing` bus, built from the same code, is the reference
that Sales calls. In production the host is a separate deployment that calls
`billing.serve("0.0.0.0:50051")`, and the reference comes from the `context_map`.

### The context, as both services build it

```python
import time
from decimal import Decimal

import pytest
from structlog.testing import capture_logs

from sincpro_framework import ApplicationService, DataTransferObject, Feature, BoundedContext
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd.exceptions import DomainError
from sincpro_framework.remote_execution import (
    Attach,
    BoundedContextOutcomeUnknown,
    BoundedContextTimeout,
    BoundedContextUnavailable,
    HostedAt,
    Scheme,
    serve_bounded_contexts,
)
from sincpro_framework.test_environment.unit import HostedBoundedContextContract


class CommandIssueInvoice(DataTransferObject):
    order_id: str
    total: Decimal


class ResponseIssueInvoice(DataTransferObject):
    number: str
    total: Decimal


class CommandTraceCall(DataTransferObject):
    pass


class ResponseTraceCall(DataTransferObject):
    tenant_id: str
    causation_id: str | None
    correlation_id: str


class CommandCloseDay(DataTransferObject):
    seconds: float


class CreditLimitExceeded(DomainError):
    pass


def build_billing() -> BoundedContext:
    billing = BoundedContext("billing", log_after_execution=False)

    @billing.feature(CommandIssueInvoice)
    class IssueInvoice(Feature):
        def execute(self, dto: CommandIssueInvoice) -> ResponseIssueInvoice:
            if dto.total > Decimal("1000"):
                raise CreditLimitExceeded(f"{dto.order_id} is over the customer's credit limit")
            return ResponseIssueInvoice(number=f"F-{dto.order_id}", total=dto.total)

    @billing.feature(CommandTraceCall)
    class TraceCall(Feature):
        def execute(self, dto: CommandTraceCall) -> ResponseTraceCall:
            execution = self.context.execution
            return ResponseTraceCall(
                tenant_id=self.context.get("tenant_id", ""),
                causation_id=execution.causation_id,
                correlation_id=execution.correlation_id,
            )

    @billing.feature(CommandCloseDay)
    class CloseDay(Feature):
        def execute(self, dto: CommandCloseDay) -> None:
            time.sleep(dto.seconds)

    return billing
```

### Host it, and point a reference at it

```python
host = serve_bounded_contexts([build_billing()], "127.0.0.1:0", Attach.THREAD)

billing = build_billing()
billing.hosted_by(f"grpc://{host.address}?timeout=5")

assert billing.is_reference and billing.is_ready
assert billing.hosted_at.scheme is Scheme.GRPC and billing.hosted_at.timeout == 5.0
```

### Sales calls it as a bus: typed answer, context and identity across

```python
class CommandConfirmSale(DataTransferObject):
    order_id: str
    total: Decimal


class ResponseConfirmSale(DataTransferObject):
    invoice: ResponseIssueInvoice
    seen_by_billing: ResponseTraceCall
    execution_id: str


sales = BoundedContext("sales", log_after_execution=False)
sales.add_dependency("billing", billing)


@sales.app_service(CommandConfirmSale)
class ConfirmSale(ApplicationService):
    billing: BoundedContext

    def execute(self, dto: CommandConfirmSale) -> ResponseConfirmSale:
        invoice = self.billing(
            CommandIssueInvoice(order_id=dto.order_id, total=dto.total), ResponseIssueInvoice
        )
        seen = self.billing(CommandTraceCall(), ResponseTraceCall)
        return ResponseConfirmSale(
            invoice=invoice, seen_by_billing=seen, execution_id=self.context.execution.execution_id
        )


with sales.context({"tenant_id": "acme", "correlation_id": "sale-77"}):
    confirmed = sales(
        CommandConfirmSale(order_id="77", total=Decimal("150.50")), ResponseConfirmSale
    )

assert isinstance(confirmed.invoice, ResponseIssueInvoice)
assert confirmed.invoice.total == Decimal("150.50")
assert confirmed.seen_by_billing.tenant_id == "acme"
assert confirmed.seen_by_billing.correlation_id == "sale-77"
assert confirmed.seen_by_billing.causation_id == confirmed.execution_id
```

### A domain error arrives as itself

```python
with pytest.raises(CreditLimitExceeded, match="over the customer's credit limit"):
    billing(CommandIssueInvoice(order_id="78", total=Decimal("5000")))
```

### The failures only a network has

```python
impatient = build_billing()
impatient.hosted_by(HostedAt(Scheme.GRPC, host.address, timeout=0.2))
with pytest.raises(BoundedContextTimeout) as late:
    impatient(CommandCloseDay(seconds=0.6))
assert isinstance(late.value, BoundedContextOutcomeUnknown)        # it may have run: verify first

stopped = serve_bounded_contexts([build_billing()], "127.0.0.1:0", Attach.THREAD)
stopped.stop(0)
unreachable = build_billing()
unreachable.hosted_by(f"grpc://{stopped.address}?timeout=2")
with pytest.raises(BoundedContextUnavailable):                     # it did not run: retry later
    unreachable(CommandIssueInvoice(order_id="79", total=Decimal("10")))
```

### A remote write does not join the local unit of work

```python
orders = MemoryRepository()
with capture_logs() as said, orders.context():
    billing(CommandIssueInvoice(order_id="82", total=Decimal("20")))
    billing(CommandIssueInvoice(order_id="83", total=Decimal("30")))

warned = [line for line in said if "from inside a unit of work" in line["event"]]
assert len(warned) == 1 and warned[0]["log_level"] == "warning"
```

### Prove it before switching traffic

```python
class TestBillingHostedElsewhere(HostedBoundedContextContract):
    def make_context(self) -> BoundedContext:
        return build_billing()

    def calls(self):
        return [
            (CommandIssueInvoice(order_id="80", total=Decimal("99.90")), ResponseIssueInvoice)
        ]

    def refusals(self):
        return [CommandIssueInvoice(order_id="81", total=Decimal("1000.01"))]


contract = TestBillingHostedElsewhere()
contract.test_every_call_is_answered_the_same_hosted_elsewhere()
contract.test_every_refusal_is_raised_the_same_hosted_elsewhere()
```

In a project's suite, pytest collects the subclass and runs those two tests.

### The context map, as the deployment writes it

```python
billing_at = HostedAt.parse_all("billing=grpcs://billing.internal:443?timeout=5")["billing"]
assert billing_at.scheme is Scheme.GRPCS and billing_at.timeout == 5.0
assert billing_at.circuit_breaker is False

host.stop(0)
```

## Configure the move

The calling service names where Billing runs. A misspelt key is refused when the conf file loads,
and an address nothing reaches when the first bus is created, naming its path (`context_map.0.at`):

```yaml
context_map:
  - bounded_context: billing
    at: grpcs://billing.internal:443?timeout=5&circuit_breaker=on
```

The environment wins per context, so one deployment overrides one entry without editing the file:

```bash
SINCPRO_CONTEXT_MAP="billing=grpcs://billing.internal:443?timeout=5"
```

The Billing service hosts the context. Pick the attachment that fits its process:

```text
billing.serve("0.0.0.0:50051")                                   its own deployment: blocks until SIGTERM
host = billing.serve("0.0.0.0:50051", Attach.THREAD)             beside a REST API, one process
host = serve_bounded_contexts(["billing.app:billing"], "0.0.0.0:50051", Attach.PROCESS)
app.router.routes.extend(open_host_routes([billing]))            HTTP: on the service's own app
host.stop()                                                      drains the calls in progress
```

To see where each operation of a composition runs, print its map. `module:name` names gateways
and buses, alone or in a list:

```bash
python -m sincpro_framework.entrypoints map my_service.http:everything
```

The `operations` section ends each row with `here` or `hosted at grpcs://…`. The same output lists
the events each context hears and the process-wide listeners.

## Reference

### Placing a context

| API | Effect |
|---|---|
| `context_map` (settings) | List of `BoundedContextAddress(bounded_context, at)`, read when each bus is created. `extra="forbid"`: a misspelt key is an error |
| `SINCPRO_CONTEXT_MAP` | `billing=grpc://b:50051?timeout=5, catalog=http://c:8000`. Wins over the conf file, per context |
| `billing.hosted_by(address, circuit_breaker=None)` | Points this bus at `address` (URL or `HostedAt`). Replaces what the map said |
| `billing.run_here()` | Runs the context in this process whatever the map says. Serving calls it |
| `billing.hosted_at` | The `HostedAt` in effect, or `None` |
| `billing.is_reference` | `hosted_at is not None` and not run here |
| `billing.is_ready` | `True` for a reference: it has nothing to build |

### Addresses

| Name | Meaning |
|---|---|
| `Scheme.GRPC` | gRPC, plaintext channel |
| `Scheme.GRPCS` | gRPC over TLS. The host certificate is verified against the system roots, or the file `GRPC_DEFAULT_SSL_ROOTS_FILE_PATH` names |
| `Scheme.HTTP`, `Scheme.HTTPS` | `POST /sincpro/contexts/execute` with the standard library client; no extra on the caller |
| `HostedAt(scheme, address, timeout=30.0, circuit_breaker=False, circuit_breaker_failures=5, circuit_breaker_open_for=30.0)` | Frozen and validated on construction. `HostedAt.parse(url)` and `HostedAt.of(value)` read a URL |
| `?timeout=` | Seconds for each call: the gRPC deadline or the HTTP socket timeout |
| `?circuit_breaker=on` | Calls fail at once with `BoundedContextUnavailable` (`retry_after` set) after `circuit_breaker_failures` calls in a row that did not reach the host. Only transport failures count; an error the host raised is an answer |
| `InvalidAddress` | Raised when an address is read: no scheme, another scheme, no port, a path, a timeout that is not positive seconds |

### Hosting

| API | Effect |
|---|---|
| `billing.serve(address, attach=Attach.FOREGROUND)` | Hosts this context over gRPC. `:0` binds a free port |
| `serve_bounded_contexts(contexts, address, attach)` | Hosts several contexts on one server. `contexts` holds buses or `module:attribute` paths |
| `Attach.FOREGROUND` | This process is the host; returns after SIGTERM or SIGINT drained the calls in progress |
| `Attach.THREAD` | Served from this process's gRPC threads; returns an `OpenHost` at once |
| `Attach.PROCESS` | Served from a subprocess tied to this one; returns an `OpenHost` once it listens |
| `OpenHost.address`, `OpenHost.pid`, `OpenHost.stop(grace=5.0)` | Where it listens, which process answers, and a draining stop |
| `open_host(contexts)` | The gRPC Open Host: `.server()` for its own server, `.mount(server)` on one of the project's |
| `open_host_routes(contexts)` | The HTTP Open Host as Starlette routes on the service's own app (`[rpc]` extra) |
| `HostTls(certificate_chain, private_key)` | The PEM files a gRPC host serves TLS with (`serve(..., tls=)`, `serve_bounded_contexts(..., tls=)`) |

The gRPC server that `serve` and `serve_bounded_contexts` start listens in plaintext unless it is given
`tls=HostTls(certificate_chain, private_key)` (PEM files by path, so an `Attach.PROCESS` host
reads them too): then it serves TLS and callers reach it at `grpcs://`. A caller verifies the
host against the system's trusted roots (`GRPC_DEFAULT_SSL_ROOTS_FILE_PATH` names a private CA).
Terminating TLS in an ingress or a mesh in front of a plaintext host works the same for callers.

```text
billing.serve("0.0.0.0:50051", Attach.FOREGROUND, HostTls("certs/billing.pem", "certs/billing.key"))
```

<a id="remote-failure"></a>

### What a call raises

| Exception | Kind | When | What the caller does |
|---|---|---|---|
| `BoundedContextUnavailable` | `UNAVAILABLE` | Nobody answered before accepting the call, the service there does not host the context, or the circuit is open | Retry later; `retry_after` says how long when the circuit set it |
| `BoundedContextOutcomeUnknown` | `UNKNOWN_OUTCOME` | The call was accepted and the connection was lost | Verify, or retry with an idempotency key, before doing it again or undoing it |
| `BoundedContextTimeout` | `UNKNOWN_OUTCOME` | The deadline passed after the call was sent; a subclass of `BoundedContextOutcomeUnknown` | As above |
| `DTODoesNotFit` | `INVALID` | A DTO or an answer does not fit the class that rebuilds it; `fields` names each one | Align the shared package |
| `UnknownDTOToExecute` | `INTERNAL` | The host's version of the context does not answer that DTO | Deploy the host with the use case |
| `BoundedContextFailed` | `INTERNAL` | The host raised a class this process never imported; `kind` and `message` hold it | Import the class, or map by `kind` |
| The host's own exception | its own | Anything else the handler raised, rebuilt with its `args` and attributes | What the caller does locally |

Error details travel up to 4096 bytes; past that the error travels by its message alone.

### Testing

| API | Proves |
|---|---|
| `HostedBoundedContextContract.make_context()` | Answers a fresh bus of the context, with its own state |
| `HostedBoundedContextContract.calls()` | `(dto, return_type)` pairs that must answer equally here and hosted |
| `HostedBoundedContextContract.refusals()` | DTOs that must raise the same class with the same message here and hosted |

## What it does not do, and known limits

- **No distributed transaction.** A remote write commits on the host, whatever the caller's unit of
  work does afterwards. Coordinate across services with events published on commit and
  compensating use cases.
- **No deadline propagation.** Each hop waits for its own address's `timeout`. A chain A → B → C
  waits up to the sum of the hops' deadlines.
- **No automatic retry.** The transports never resend a call, because a Command that already wrote
  would write twice. Retrying is the caller's decision, guided by the exception's kind.
- **No mutual TLS.** `grpcs://` verifies the server; the caller authenticates with service tokens,
  not client certificates.
- **Context values arrive as JSON values.** A `Decimal` in the context reaches the host as a string
  and an enum member as its value. A value JSON cannot write (a lock, a connection) stays in the
  caller's process, with a warning. DTO fields keep their types, because the DTO class rebuilds
  them.
- **No schema negotiation.** Compatibility is "the DTO fits". A renamed DTO or a removed required
  field fails the call with `UnknownDTOToExecute` or `DTODoesNotFit`.
- **Same code on both ends.** The Open Host serves the project's own services running the same
  package. Publishing a contract to third parties is a [public gateway](README.md)'s job.

[Hosting and forwarding implementation](../../sincpro_framework/remote_execution/) ·
[Caller side](../../sincpro_framework/remote_execution/entrypoint/hosted_bounded_context.py) ·
[Failure codec](../../sincpro_framework/remote_execution/domain/failure_codec.py) ·
[Hosted-context contract](../../sincpro_framework/test_environment/unit/contracts/hosted_bounded_context.py) ·
[Across-services tests](../../tests/remote_execution/test_across_services.py) ·
[Contract suite](../../tests/remote_execution/test_contract.py) ·
[Circuit breaker tests](../../tests/remote_execution/test_remote_circuit_breaker.py) ·
[Two doors tests](../../tests/remote_execution/test_two_doors.py) ·
[Context propagation](../core/context.md#propagation)
