# Liveness and readiness

Liveness answers whether the process can respond. Readiness answers whether the host is ready to receive its work with the configured dependencies. Register checks for resources the service actually needs and bound their execution time.

## Should the host restart or stop receiving traffic?

A service can answer probes while its required database is unavailable. Restarting every healthy process may add load without restoring the database. A readiness check lets the deployment withdraw traffic during the outage. A liveness check answers whether the host process itself can still respond.

Test a dependency becoming unavailable and recovering. Use the distinction to configure traffic routing and deployment monitoring.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### Checks by name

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


ocr.build_root_bus()
settings = {"OCR_LICENSE": "key-of-the-tenant"}


def store_answers() -> None:
    raise ConnectionError("valkey:6379 refused the connection")


gateway = FastApiGateway([ocr])
gateway.readiness.add("python", lambda: shutil.which("python3") is not None)   # a binary
gateway.readiness.add("license", lambda: bool(settings.get("OCR_LICENSE")))   # a key
gateway.readiness.add("valkey", store_answers, timeout=timedelta(milliseconds=300))   # a store

report = gateway.readiness.report()
assert [(one.name, one.ready) for one in report.checks] == [
    ("buses", True), ("python", True), ("license", True), ("valkey", False),
]
assert report.failing()[0].detail == "ConnectionError: valkey:6379 refused the connection"
```

### What a probe reads

```python
client = TestClient(gateway.app())

assert client.get("/healthz").status_code == 200       # alive: nothing to restart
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

### On every wire

```python
from sincpro_framework.entrypoints import RpcGateway

rpc = RpcGateway({"ocr": ocr})
rpc.readiness = gateway.readiness
assert TestClient(rpc.app()).get("/readyz").status_code == 200
```
