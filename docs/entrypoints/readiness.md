# Liveness and readiness

Whoever runs a service asks it two different things. Is it alive? If it is not, start it again. Is it
ready? If it is not, send it no traffic until it is. Every HTTP gateway answers both, at `/healthz` and
`/readyz`. The project says what being ready means: the database it reads, the key it signs with, the
program it calls.

## The problem: one address for two questions

The scanning service has a `/health` that asks the database. One night the database restarts. Every
replica answers that it is not well, the orchestrator starts all of them again, and none of it brings
the database back: now the service starts from nothing at the worst moment. The other extreme is as
bad. A `/health` that always says yes sends documents to a replica whose license never loaded, and each
one fails.

## The engineering concept

- Kubernetes tells them apart as
  [liveness and readiness probes](https://kubernetes.io/docs/concepts/configuration/liveness-readiness-startup-probes/):
  the first restarts a container, the second takes it out of the balancer.
- It is the [Health Check API](https://microservices.io/patterns/observability/health-check-api.html)
  pattern (Richardson).
- A check of something every replica shares takes them all out at once. When that is worse than serving
  a part, leave it out: Amazon's
  [Implementing health checks](https://aws.amazon.com/builders-library/implementing-health-checks/)
  explains the trade.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| A `/health` written by hand | A route that asks everything | Slow as the sum of what it asks; one that hangs hangs the probe |
| Spring Boot Actuator | Indicators in a liveness group and a readiness group | Complete. Each indicator is a class |
| ASP.NET Core health checks | Registered functions, filtered by tag | The project maps each tag to an address |
| A probe of the port only | The orchestrator opens a connection | Says the process listens, and nothing of what it needs |

## How Sincpro does it, and why

- **Alive asks nothing of anybody.** `/healthz` answers 200 while every bus of the gateway is built.
  No dependency of the service can make it be restarted.
- **Ready is what the project registers.** A check is a function with a name: it is ready unless it
  raises or answers `False`. What it raised is the detail.
- **Each check has its own time.** They run at once, each in a thread of its own, one second at most
  unless said otherwise. The report takes as long as the slowest, never the sum.
- **A check that hangs is asked once.** The next probe waits for the run that is still going, so a
  dependency that never answers holds one thread and not one per probe.
- **The answer names the culprit.** A 503 is the [problem](../core/failures.md#one-problem) every
  failure is, with each check beside it: whoever is on call reads which one it was.

```mermaid
flowchart LR
    Probe["Orchestrator"] -->|GET /healthz| Alive{"Every bus<br/>built?"}
    Alive -- no --> Restart["503: start it again"]
    Alive -- yes --> Up["200"]
    Probe -->|GET /readyz| Checks["Every check at once,<br/>each with its time"]
    Checks -- all pass --> Traffic["200: send it traffic"]
    Checks -- one fails --> Out["503: no traffic,<br/>nothing restarted"]
```

## Executable example

### Say what the service needs

```python
import shutil
from datetime import timedelta

from starlette.testclient import TestClient

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.entrypoints import FastApiGateway


class CommandScan(DataTransferObject):
    pages: int


class ResponseScan(DataTransferObject):
    pages: int


ocr = UseFramework("ocr", log_after_execution=False)


@ocr.feature(CommandScan)
class Scan(Feature):
    def execute(self, dto: CommandScan) -> ResponseScan:
        return ResponseScan(pages=dto.pages)


settings = {"OCR_LICENSE": "key-of-the-tenant"}


def store_answers() -> None:
    raise ConnectionError("valkey:6379 refused the connection")


gateway = FastApiGateway([ocr])
gateway.readiness.add("python", lambda: shutil.which("python3") is not None)   # a program
gateway.readiness.add("license", lambda: bool(settings.get("OCR_LICENSE")))   # a key
gateway.readiness.add("valkey", store_answers, timeout=timedelta(milliseconds=300))   # a store

report = gateway.readiness.report()
assert [(one.name, one.ready) for one in report.checks] == [
    ("buses", True), ("python", True), ("license", True), ("valkey", False),
]
assert report.failing()[0].detail == "ConnectionError: valkey:6379 refused the connection"
```

### What the orchestrator reads

```python
client = TestClient(gateway.app())

assert client.get("/healthz").status_code == 200       # alive: nothing to start again
not_ready = client.get("/readyz")
assert not_ready.status_code == 503
said = not_ready.json()
assert (said["kind"], said["next_step"]) == ("unavailable", "retry_later")
assert said["detail"] == "not ready: valkey (ConnectionError: valkey:6379 refused the connection)"
assert [one["name"] for one in said["checks"] if not one["ready"]] == ["valkey"]

gateway.readiness.remove("valkey")
ready = client.get("/readyz").json()
assert ready["ready"] and len(ready["checks"]) == 3
```

### One list for every gateway of the process

```python
from sincpro_framework.entrypoints import RpcGateway

rpc = RpcGateway({"ocr": ocr})
rpc.readiness = gateway.readiness
assert TestClient(rpc.app()).get("/readyz").status_code == 200
```

## Reference

| Name | What it does |
|---|---|
| `gateway.readiness` | The checks of a gateway, `buses` the first of them. Assign the ones of another gateway to share them |
| `.add(name, check, timeout=None)` | One more. `check()` is ready unless it raises or answers `False`. A name added again is replaced |
| `.remove(name)` | One less |
| `.report()` | A `ReadinessReport`: `ready`, `checks`, and `failing()` |
| `CheckReport` | `name`, `ready`, `detail`, `seconds` |
| `ReadinessChecks(timeout=timedelta(seconds=1))` | A list with another time by default |
| `gateway.is_healthy()` | What `/healthz` asks |

| Wire | Alive | Ready |
|---|---|---|
| `FastApiGateway`, `RestGateway`, `RpcGateway` | `GET /healthz` | `GET /readyz` |
| `GrpcGateway` | the channel is open | `grpc.health.v1.Health`, from the same checks ([gRPC](grpc.md)) |

`health_path=` and `ready_path=` of `app()` move them, and `None` serves none. Neither is in the OpenAPI
document. What to write in a manifest is in [deploy a service](deployment.md).

## What it does not do

- **It stores no result.** Each probe runs the checks again, so a check has to be cheap: a `PING`, never
  a query over a table.
- **It repairs nothing.** A [circuit breaker](../application_components/reliability/circuit-breaker.md)
  is what stops calling a service that is down.
- **It needs a probe that waits longer than the slowest check.** Kubernetes waits one second by default:
  with a check of three, raise `timeoutSeconds`, or the detail never reaches anybody.
- **It is for whoever runs the service.** Keep both addresses off the public entrance: a 503 says what
  the service depends on.

[Checks](../../sincpro_framework/entrypoints/services/readiness.py) ·
[Tests](../../tests/entrypoints/test_readiness.py) ·
[Deploy a service](deployment.md) · [Verify a composed service](../application_components/operate.md)
