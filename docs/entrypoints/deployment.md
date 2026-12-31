# Deploy a service

A Sincpro service is one codebase that composes several bounded contexts and publishes them
through one or more gateways. This page covers the decisions a deployment makes around that
codebase: where each context runs, how the release names itself, how the orchestrator probes it,
how the public surface is laid out on a host, and how to read the composed service before it
takes traffic.

## The problem

A company starts a product with Billing and Payments. In the first months one team owns both,
traffic is low, and the cheapest operation is one process with one database. A year later
Payments must run in an isolated network segment for its card processor, and it must scale on its
own during the end-of-month peak.

Without a topology story, the split is a rewrite. Every `payments(...)` call inside Billing
becomes an HTTP client with its own DTOs, its own error mapping and its own retries. The two
sides drift: a field added on the host is unknown to the caller, a domain error turns into a
generic 500, and the trace stops at the network boundary.

Operations suffer in parallel. A database outage makes the orchestrator restart every pod
because the only probe checks "can the process answer". An error report names the bus but not
the image that produced it, so nobody knows whether the hotfix is live. A reviewer cannot tell
from the code which operations a deployment publishes and which of them run on another host.

## The engineering concepts

- **Build, release, run, with configuration in the environment.** The
  [Twelve-Factor App](https://12factor.net/) separates the immutable build from the release
  (build plus configuration) and keeps configuration in environment variables
  ([config](https://12factor.net/config), [build, release, run](https://12factor.net/build-release-run)).
  The same image runs in every environment; only its configuration changes.
- **Monolith first.** Martin Fowler's [MonolithFirst](https://martinfowler.com/bliki/MonolithFirst.html)
  starts with a well-modularized monolith and extracts services once the boundaries are proven.
  The boundaries are the [bounded contexts](https://martinfowler.com/bliki/BoundedContext.html)
  of Domain-Driven Design.
- **Context Map and Open Host Service.** In Evans' strategic design, the context map records how
  bounded contexts relate and reach each other, and an Open Host Service is a context that
  publishes a protocol for the others ([DDD Reference](https://www.domainlanguage.com/ddd/reference/)).
- **Liveness and readiness probes.** Kubernetes restarts a container whose liveness probe fails
  and removes a pod from Service endpoints while its readiness probe fails
  ([probes](https://kubernetes.io/docs/concepts/configuration/liveness-readiness-startup-probes/)).
  microservices.io names the same idea the
  [Health Check API](https://microservices.io/patterns/observability/health-check-api.html).
- **Release identity on telemetry.** OpenTelemetry identifies the emitter with the
  `service.name` and `service.version`
  [resource attributes](https://opentelemetry.io/docs/specs/semconv/resource/#service); error
  trackers group events by [release](https://docs.sentry.io/product/releases/).

## How the industry solves it, and the alternatives

| Approach | Where it appears | Trade-off |
|---|---|---|
| Microservices from day one | One repository and one HTTP client per service, clients generated from OpenAPI | Clear runtime boundaries. Every call pays network latency and partial failure from the first release, and boundaries are frozen before they are understood. |
| Modular monolith with in-process calls only | Django apps, Spring modules, Odoo addons | Cheap to run and refactor. Extracting a module later replaces every call site with a remote client. |
| Location-transparent runtime | Dapr service invocation, Axon's distributed command bus, Orleans grains | The call looks the same wherever the target runs. It needs a sidecar, a server or a cluster runtime beside the application. |
| Health endpoints from the framework | Spring Boot Actuator health groups, ASP.NET Core health checks | Probes come with the framework; the application registers the dependencies that decide readiness. |

## How Sincpro does it, and why

Sincpro takes the location-transparent approach inside the library, with no sidecar: the bus is
the API, and where a bounded context runs is configuration. A service starts as a monolith and
splits a context without changing its callers.

### Topology: one process first, a context on its own host later

Every bounded context is one `BoundedContext`. A process composes the ones it needs, and a
gateway publishes them. By default every context runs in the process that composes it.

A context runs elsewhere when the configuration says so. The calling process then holds a
**reference**: a `BoundedContext` with the same registrations that forwards each execution to the host,
never builds its Features and never resolves its dependencies. `payments(command, Response)` is
the same call in both topologies; the answer is the declared DTO, and a domain error arrives as
its own class. Only failures of the network itself are new (`BoundedContextUnavailable`,
`BoundedContextTimeout`, `BoundedContextOutcomeUnknown`), described in
[remote bounded contexts](remote-contexts.md#remote-failure).

```mermaid
flowchart LR
    subgraph One["Release 1 · one process"]
        G1["RestGateway"] --> B1["billing bus"]
        G1 --> P1["payments bus"]
        B1 -- "payments(command)" --> P1
    end
    subgraph Split["Release 2 · payments on its own host"]
        G2["RestGateway"] --> B2["billing bus"]
        G2 --> R2["payments reference"]
        B2 -- "payments(command)" --> R2
        R2 -- "gRPC · grpcs://payments.internal" --> H2["payments.serve(...)"]
        H2 --> P2["payments bus"]
    end
    One -. "context_map entry, same code" .-> Split
```

Where a context runs is decided in this order, the last one applied winning:

1. Creating the bus applies the configuration: the `context_map` of the settings file, then
   `SINCPRO_CONTEXT_MAP` per context.
2. `billing.hosted_by(address)` in code replaces it for that bus.
3. `billing.run_here()`, which serving the context also applies, keeps the context in this process
   whatever the map says. A host whose map names itself never calls itself.

The host side is one line in the shape its deployment already has. `payments.serve(address)`
blocks as the process's main loop, `Attach.THREAD` serves beside a REST API, `Attach.PROCESS`
starts a subprocess tied to the caller, and `open_host_routes([...])` mounts the open host on an
existing HTTP app. A `grpcs://` address uses TLS; `grpc://` is plaintext for a controlled
network.

Why this shape: the split happens when the boundary is proven, not when the project starts, and
it costs a configuration entry plus a host process. The caller keeps its typed contract, its
error classes and its trace. Before the switch, the
[hosted-context contract](remote-contexts.md) proves that the context answers the same on both
sides.

### Release identity: `APP_RELEASE`

Every deployed Sincpro service sets `APP_RELEASE` to the reference of the artifact it runs,
usually the image reference:

```bash
APP_RELEASE=registry.example.com/team/billing-api:3.4.1
```

The framework reads it verbatim and derives the identity every signal carries:

| Attribute | Value for the example | Carried on |
|---|---|---|
| `release` | `registry.example.com/team/billing-api:3.4.1` | Logs, OpenTelemetry resource, metrics, GlitchTip/Sentry release |
| `service.name` | `billing-api`: the artifact without registry and tag | Logs, resource, metrics, GlitchTip |
| `service.version` | `3.4.1`: the tag (a `@sha256:` digest yields no version) | Logs, resource, metrics, GlitchTip |

The bounded context is not part of the service name. Two buses of one deployment share the
release and are told apart by `sincpro.context` on spans and metrics and by the
`sincpro.instance` tag in GlitchTip. `OTEL_SERVICE_NAME` names the deployment only when
`APP_RELEASE` is absent. A bus built by an installed library reports that library's distribution
and version, so a Sincpro library running inside another product reports itself, not its host.
[Observability](../application_components/observability.md) lists the rest of the correlation
fields.

Why one variable: the image reference is already the immutable name of the build, and the
deployment manifest already knows it. Setting it once makes logs, traces, metrics and error
reports agree on which build produced them, with no per-signal configuration.

### Probes: liveness restarts, readiness withdraws traffic

Every HTTP gateway serves `GET /healthz` and `GET /readyz` at the root of its app. `/healthz`
answers 200 while every bus of the gateway is built. `/readyz` runs the registered readiness
checks concurrently, each bounded by its own timeout, and answers 503 with a problem body naming
the failing check while any of them fails. The gRPC gateway answers the standard
`grpc.health.v1.Health` service from the same check and reports `NOT_SERVING` once it drains on
`SIGTERM`. Checks, timeouts and response shapes are specified in
[liveness and readiness](readiness.md).

```yaml
# Kubernetes container spec: the probes reach the pod, never the public ingress
livenessProbe:
  httpGet: { path: /healthz, port: 8000 }
  periodSeconds: 10
readinessProbe:
  httpGet: { path: /readyz, port: 8000 }
  periodSeconds: 5
  failureThreshold: 2
```

Why two probes: a database outage is a reason to stop routing traffic to the pod, not a reason
to restart it. Restarting every replica during an outage adds load and does not restore the
database.

### Process logs: one line and one span per request

A bus traces and logs its use cases. A request that never reaches one — a 401 of the host, a 413
of a body limit, a path that does not exist — is seen only by the process that serves it:

```text
from sincpro_framework.observability.http import configure_process_logging, http_middleware

configure_process_logging("INFO")                # uvicorn and httpx in the framework's format
application = http_middleware(gateway.app())     # one line and one server span per request
```

The host writes these two lines, once, around the outermost application: several gateways mounted
in one process still leave one line per request.

<a id="map-the-service"></a>

### Read the composed service before it takes traffic

`python -m sincpro_framework.entrypoints map module:targets` prints, without serving anything,
what a composition root publishes and where each operation runs, every domain event each
bounded context hears, and the listeners that hear every execution of the process. `targets`
names a gateway, a bus, or a list mixing both. Every bus a gateway was given is read as well,
even one that publishes nothing, and two buses with the same name are both listed.

```bash
python -m sincpro_framework.entrypoints map shop.http:everything
```

The command prints only the map on stdout; the framework's own logs go to stderr, so a CI step
stores the output as an artifact or diffs it between releases. The sibling command
`routes module:gateways` prints the operations table alone and flags routing problems,
`architecture module:targets` prints how each context is built as JSON
([architecture map](../application_components/architecture-map.md)), and
`export-client-contract` writes each context's [client contract](contracts.md#export).

## Executable example

The example composes Billing and Payments behind one REST gateway and an Audit context that
only listens to an event. It reads the map as a monolith, places Payments on another host with
`hosted_by`, reads the map again, and probes the app. The blocks run top to bottom as one module.

```python
import contextlib
import io
from dataclasses import dataclass

from starlette.testclient import TestClient

from sincpro_framework import DataTransferObject, Feature, BoundedContext
from sincpro_framework.ddd import DomainEvent
from sincpro_framework.entrypoints import RestGateway, Profile
from sincpro_framework.entrypoints.__main__ import main


class CommandIssueInvoice(DataTransferObject):
    customer: str
    amount: int


class ResponseIssueInvoice(DataTransferObject):
    number: str


class CommandCapturePayment(DataTransferObject):
    invoice: str
    amount: int


class ResponseCapturePayment(DataTransferObject):
    captured: bool


@dataclass(kw_only=True)
class InvoicePaid(DomainEvent):
    name = "billing.invoice.v1.paid"


billing = BoundedContext("billing", log_after_execution=False)


@billing.feature(CommandIssueInvoice)
class IssueInvoice(Feature):
    def execute(self, dto: CommandIssueInvoice) -> ResponseIssueInvoice:
        return ResponseIssueInvoice(number="F-0001")


payments = BoundedContext("payments", log_after_execution=False)


@payments.feature(CommandCapturePayment)
class CapturePayment(Feature):
    def execute(self, dto: CommandCapturePayment) -> ResponseCapturePayment:
        return ResponseCapturePayment(captured=True)


audit = BoundedContext("audit", log_after_execution=False)


@audit.feature(InvoicePaid)
class RecordPaidInvoice(Feature):
    def execute(self, dto: InvoicePaid) -> None:
        return None
```

The composition root exports `everything`, the target the command reads. The helper runs the
command's entry function exactly as `python -m sincpro_framework.entrypoints map` does and keeps
what it prints.

```python
gateway = RestGateway([billing, payments], profile=Profile.RPC)
everything = [gateway, audit]


def service_map_text() -> str:
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        main(["map", f"{__name__}:everything"])
    return printed.getvalue()


monolith = service_map_text()
assert "/billing/command-issue-invoice" in monolith
assert monolith.count("  here\n") == 2
assert "billing.invoice.v1.paid  audit            RecordPaidInvoice" in monolith
```

Placing Payments on another host changes one line of composition and one column of the map. The
published route stays the same.

```python
payments.hosted_by("grpcs://payments.internal:50051?timeout=5")

split = service_map_text()
capture = next(line for line in split.splitlines() if "CommandCapturePayment" in line)
assert "/payments/command-capture-payment" in capture
assert capture.endswith("hosted at grpcs://payments.internal:50051?timeout=5")
assert payments.is_reference and not billing.is_reference
```

The printed map for the split release:

```text
operations
method  path                               dto                    handler         access  role     runs
POST    /billing/command-issue-invoice     CommandIssueInvoice    IssueInvoice    open    command  here
POST    /payments/command-capture-payment  CommandCapturePayment  CapturePayment  open    command  hosted at grpcs://payments.internal:50051?timeout=5

events heard
event                    bounded context  handler
billing.invoice.v1.paid  audit            RecordPaidInvoice

process listeners
none
```

The same app answers the orchestrator's probes. With no check registered beyond the built-in
one, the service is ready as soon as its buses are.

```python
client = TestClient(gateway.app())
assert client.get("/healthz").status_code == 200
ready = client.get("/readyz").json()
assert ready["ready"] and [one["name"] for one in ready["checks"]] == ["buses"]
```

<a id="stage-a-deployment"></a>

## Stage a deployment

1. **Read the map.** Run `map` against the composition root the image starts. Confirm every
   published operation, its access and where it runs. Keep the output with the release.
2. **Bind and discover.** Configure the prefix of each context group as the client sees it and
   the discovery URL the gateway serves. Mount the app at its path, then read the published
   contract through the same ingress the client uses.
3. **Configure state.** Choose the domain database and run the registered
   [migrations](../core/persistence/migrations.md). Configure the shared stores for the
   capabilities that coordinate replicas. A shared database for domain rows does not make
   working drafts or notice channels shared; each follows its own
   [store selection](../core/context.md#store-selection).
4. **Name the release.** Set `APP_RELEASE` to the image reference in the deployment manifest.
5. **Probe.** Register a readiness check for each dependency the service needs to answer, point
   the orchestrator at `/healthz` and `/readyz`, and keep both off the public ingress.
6. **Establish the access boundary.** Wire the identity provider into the operation's context and
   call allowed and denied operations through the public entrypoint.
7. **Exercise recovery.** Route a read or update to a different replica. Interrupt a write's
   response and recover the result through the operation's identity or read path. Take each
   provider away and watch readiness and the error the caller receives.
8. **Release the contract.** Keep the contract produced by the deployed configuration and run
   previous clients against it before switching traffic. The
   [verification exercises](../application_components/operate.md) are the acceptance tests.

## Lay out the public surface

One product host serves the service and its web. `/api` belongs to the service and every other
path to the web; the second segment names the wire, never a business resource.

```text
acme.example.com
  /api/rest/v1/...      REST: RestGateway, discovery at /api/rest/v1/openapi.json
  /api/mcp              MCP: McpGateway over Streamable HTTP
  /api/files/{token}    a record's file, by the signed link its answer carried
  /api/changes          change notices over server-sent events
  /*                    the web application
  /healthz /readyz      at the process root, for the orchestrator only
```

A group's `prefix` replaces `/{alias}` on REST, so the version goes into the prefix:
`api.group(billing, prefix="/api/rest/v1/billing")`, with `files_path` and `changes_path` set on
`api.app(...)`. Each wire keeps its own credential and failure model even when it shares a host.
A separate host is for a separate trust boundary, such as a sign-in or an MCP server several
products share, not for a separate wire.

| Deployment choice | What to confirm |
|---|---|
| Route through an ingress | The ingress keeps the path the mounted gateway expects and supports streaming for MCP and change notices. |
| Publish a gateway surface | The manifest, the access policy and the discovery URL match the intended deployment. |
| Mount several wires | Each authenticates its own way, even on one host. |
| Run several replicas | Stores, notice channels and broker subscriptions match the shared-state topology. |
| Split a context | The `context_map` entry, the host's `serve(...)` and a passing hosted-context contract. |

## Reference

| Name | Kind | What it does |
|---|---|---|
| `python -m sincpro_framework.entrypoints map <module:targets>` | Command | Prints operations with where each runs, events heard per context, and process listeners. |
| `python -m sincpro_framework.entrypoints routes <module:gateways>` | Command | Prints the operations table and routing problems. |
| `python -m sincpro_framework.entrypoints export-client-contract <module:gateways> <out_dir> [--events]` | Command | Writes `<alias>.contract.json` per bounded context. |
| `APP_RELEASE` | Environment | The release identity: verbatim `release`, derived `service.name` and `service.version`. |
| `OTEL_SERVICE_NAME` | Environment | The deployment's name when `APP_RELEASE` is absent. |
| `context_map` | Settings | `[{bounded_context, at}]`: the bounded contexts another service hosts. |
| `SINCPRO_CONTEXT_MAP` | Environment | `billing=grpc://host:port?timeout=5,...`, winning over `context_map` per context. |
| `BoundedContext.hosted_by(address, circuit_breaker=None)` | Method | Places the context on a host in code; `address` is a URL or a `HostedAt`. |
| `BoundedContext.run_here()` | Method | Keeps the context in this process whatever the map says. |
| `BoundedContext.serve(address, attach=Attach.FOREGROUND)` | Method | Hosts the context over gRPC; `Attach.THREAD` and `Attach.PROCESS` return an `OpenHost`. |
| `BoundedContext.is_reference`, `BoundedContext.hosted_at` | Properties | Whether the bus forwards its calls, and to which address. |
| `Scheme` | StrEnum | `GRPC`, `GRPCS` (TLS), `HTTP`, `HTTPS`. |
| `Attach` | StrEnum | `FOREGROUND`, `THREAD`, `PROCESS`. |
| `GET /healthz`, `GET /readyz` | Routes | Liveness and readiness on every HTTP gateway; see [readiness](readiness.md). |

## What it does not do

- It does not deploy anything. Images, manifests, ingress rules and secrets belong to the
  project's pipeline; the framework reads the configuration they set.
- A remote write is not part of the caller's transaction. A remote call sent from inside a local
  unit of work logs a warning once per DTO; recovery follows the
  [remote failure contract](remote-contexts.md#remote-failure).
- The map reads the composition in one process. It does not contact the hosts it names, so a
  `hosted at` line states the configuration, not that the host is up. Readiness checks and the
  hosted-context contract cover reachability and equivalence.
- `APP_RELEASE` is taken as given. The framework does not compare it with the running image.

[Command implementation](../../sincpro_framework/entrypoints/__main__.py) ·
[Service map](../../sincpro_framework/entrypoints/entrypoint/service_map.py) ·
[Hosting and forwarding](../../sincpro_framework/remote_execution/) ·
[Release identity](../../sincpro_framework/observability/domain.py) ·
[Service map tests](../../tests/entrypoints/test_service_map.py) ·
[Readiness](readiness.md) · [Remote bounded contexts](remote-contexts.md) ·
[Contracts](contracts.md) · [Verify a composed service](../application_components/operate.md)
