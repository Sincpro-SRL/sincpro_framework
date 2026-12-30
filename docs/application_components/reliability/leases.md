# Leases

A lease coordinates temporary ownership of a key, for example a scheduled computation or a job that should have one active owner. All contenders must share the provider and namespace.

## What if an owner pauses past expiry?

Worker A acquires a lease, pauses, and resumes after worker B has acquired the expired key. Both processes can now reach the business operation. Expiring ownership lets B make progress. Where a stale effect would be harmful, the destination needs a version check or another way to refuse it.

Expiry constrains how long the lease protects work. Long-running effects need a strategy for renewal, stopping or rejecting stale holders. A lease and an idempotency key solve different parts of a retry protocol.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### Taking a name

```python
from datetime import timedelta

from sincpro_framework.data_layer.store import LeaseLost, Leases, LeaseState, LeaseTaken
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue

leases = Leases(InMemoryKeyValue())                    # RedisKeyValue, DynamoKeyValue on replicas

with leases.held("sandbox:S-1", owner="worker-a", ttl=timedelta(minutes=2)) as lease:
    assert leases.state("sandbox:S-1") is LeaseState.HELD
    lease.check()                                       # LeaseLost once somebody else may hold it
    try:
        with leases.held("sandbox:S-1", owner="worker-b"):
            pass
    except LeaseTaken as taken:
        assert taken.holder == "worker-a"

assert leases.state("sandbox:S-1") is LeaseState.FREE
```

### A holder that went quiet

```python
from datetime import UTC, datetime

clock = [datetime(2026, 10, 23, tzinfo=UTC)]
quiet = Leases(InMemoryKeyValue(now=lambda: clock[0]))

first = quiet.take("import:2026-10-23", owner="worker-a", ttl=timedelta(minutes=2))
clock[0] += timedelta(minutes=3)                        # it stopped renewing, without releasing

assert quiet.state("import:2026-10-23") is LeaseState.EXPIRED     # not FREE: it may still be at it
assert quiet.holder("import:2026-10-23") == "worker-a"

second = quiet.take("import:2026-10-23", owner="worker-b", ttl=timedelta(minutes=2))
assert first is not None and second is not None and second.fence > first.fence
try:
    first.renew()                                       # it woke up: the name is no longer its
except LeaseLost:
    pass
assert quiet.holder("import:2026-10-23") == "worker-b"
```

### A pipeline that holds one

```python
from sincpro_framework import ApplicationService, DataTransferObject, Feature, UseFramework
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.plugins.pipelines import Pipeline, PipelineRun, PipelineRuns, PipelineState


class CommandImportDay(DataTransferObject):
    run_id: str


class CommandReadFile(DataTransferObject):
    run_id: str


imports = UseFramework("imports-leased", log_after_execution=False)
imports.store_context_in(InMemoryContexts())


@imports.feature(CommandReadFile)
class ReadFile(Feature):
    def execute(self, dto: CommandReadFile) -> None:
        return None


@imports.app_service(CommandImportDay)
class ImportDay(Pipeline, ApplicationService):
    steps = [CommandReadFile]
    lease = timedelta(minutes=2)                        # one run of a run_id at a time


done = imports(CommandImportDay(run_id="2026-10-23"), PipelineRun)
assert done.state is PipelineState.SUCCEEDED

with imports.context({}):
    assert PipelineRuns.of().abandoned("imports-leased.CommandImportDay") == []
```
