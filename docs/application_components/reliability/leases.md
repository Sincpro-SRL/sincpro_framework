# Leases

A lease is the ownership of a name for a while: the import of a day, a machine being prepared, a report
that takes ten minutes. One owner holds it at a time across every replica. It renews it while it works,
and when it dies the name comes back by itself.

## The problem: two workers on the same file

The import of the day takes eight minutes and runs on whichever replica is asked. Somebody asks twice.
Both replicas read the same file, and every sale of the day is stored two times. A flag in a table fixes
it, until the replica that had raised it is killed halfway: nobody lowers the flag, and the import does
not run again until a person looks. A lock with an expiry fixes that too, and brings the last case. The
first worker only paused, its time ran out, a second one began, and now the first one wakes up and goes
on writing.

## The engineering concept

- A **lease** (Gray and Cheriton, [1989](https://doi.org/10.1145/74851.74870)) is a lock with a time: it
  protects while its holder renews it, and needs nobody to release it.
- A **fencing token** ([Kleppmann](https://martin.kleppmann.com/2016/02/08/how-to-do-distributed-locking.html))
  is a number that grows with each holder. No lock can stop a process that woke up late; what receives
  its writes can, by refusing a number older than the last one it saw.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| `SELECT … FOR UPDATE` | The database holds the row until the transaction ends | Exact, for as long as a transaction. A connection waits for ten minutes |
| Advisory locks of PostgreSQL | A lock tied to a connection | Released if the connection drops. One database |
| [Redis locks](https://redis.io/docs/latest/develop/clients/patterns/distributed-locks/) | A key with an expiry | Quick. Renewing and the fencing token are for whoever uses it |
| ZooKeeper, etcd | A service of consensus | The strongest guarantee. One more system to run |

## How Sincpro does it, and why

- **It lives where the context is stored.** Memory, Redis, Valkey, Memcached or DynamoDB: the store the
  replicas already share. `use_context().leases()` gives the ones of the bus.
- **Taking is one atomic operation**, and renewing and releasing are *only if it is still mine*. A holder
  whose time passed can neither extend nor free the lease somebody else took.
- **It is renewed while the block runs.** A thread renews it every third of its time. A store that does
  not answer is asked again at the next turn, so a short outage loses nothing.
- **Expired is not free.** A holder that stopped renewing without releasing may still be working. The name
  says `EXPIRED`, and who held it, until somebody takes it.
- **Each holder has its number.** `lease.fence` is one more than the last one: write it beside what the
  work changes, and refuse an older one.

```mermaid
sequenceDiagram
    participant A as worker-a
    participant Store as Store of the context
    participant B as worker-b
    participant Target as What the work writes
    A->>Store: take import:2026-10-23
    Store-->>A: fence 1
    Note over A: pauses past its time
    B->>Store: take import:2026-10-23
    Store-->>B: fence 2
    B->>Target: write, fence 2
    A->>Target: write, fence 1
    Target-->>A: refused, it has seen 2
    A->>Store: renew
    Store-->>A: LeaseLost
```

## Executable example

### Hold a name while the work runs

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

### What receives the writes refuses the late one

```python
stored: dict[str, tuple[int, str]] = {}


def write(day: str, content: str, fence: int) -> bool:
    last, _ = stored.get(day, (0, ""))
    if fence < last:
        return False
    stored[day] = (fence, content)
    return True


assert write("2026-10-23", "the sales, by worker-b", second.fence)
assert not write("2026-10-23", "the sales, by worker-a", first.fence)
```

### A pipeline that holds one

```python
from sincpro_framework import ApplicationService, DataTransferObject, Feature, BoundedContext
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.plugins.pipelines import Pipeline, PipelineRun, PipelineRuns, PipelineState


class CommandImportDay(DataTransferObject):
    run_id: str


class CommandReadFile(DataTransferObject):
    run_id: str


imports = BoundedContext("imports-leased", log_after_execution=False)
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

## Reference

### `Leases` (`sincpro_framework.data_layer.store`)

| Name | What it does |
|---|---|
| `use_context().leases()` | The ones of the running bus, in its store |
| `Leases(store, prefix="sincpro:lease", remember_for=timedelta(days=7))` | Over any `KeyValueStore`. The last holder of a name is remembered for a week |
| `.held(name, owner="", ttl=timedelta(minutes=1), renew_every=None)` | For a `with`: taken, renewed every third of `ttl`, released at the end |
| `.take(name, owner="", ttl=timedelta(minutes=1))` | A `Lease`, or `None` when somebody holds it. Renewing it is up to the caller |
| `.state(name)` | `FREE`, `HELD`, or `EXPIRED`: nobody renews it and nobody released it |
| `.holder(name)` | Who holds it, or held it when it expired. `None` when it is free |

| `Lease` | |
|---|---|
| `.fence` | One more than the last holder's |
| `.check()` | Raises `LeaseLost` once a renewal found it taken: ask between two steps |
| `.renew()`, `.release()` | By hand, for one that was taken with `take` |

| Raised | Kind | It means |
|---|---|---|
| `LeaseTaken`, with its `holder` | `in_progress` | Somebody holds it: over HTTP, 409 with `Retry-After` |
| `LeaseLost` | `conflict` | Its time passed: what follows is no longer protected |

### Where the framework uses one

A [pipeline](../pipelines.md) with `lease=`, the turn of an [interaction](../interactions.md), the
renewal of a [token](../identity/oauth-client.md) and the attempts of a
[login](../identity/accounts.md).

## What it does not do

- **It cannot stop who woke up late.** Between the last renewal and its next `check`, a holder can write.
  Where that would hurt, compare the fence.
- **It is not a lock of a row.** For one transaction, the database's is exact and simpler:
  [`for_update`](../../core/persistence/transactions.md).
- **It puts nobody in a queue.** Whoever finds it taken is told so, and decides when to ask again.
- **It does not make an effect happen once.** Two runs, one after the other, both had the lease. That is
  [idempotency](idempotency.md).

[Leases](../../../sincpro_framework/data_layer/store/entrypoint/leases.py) ·
[Tests](../../../tests/data_layer/store/test_leases.py) · [Pipelines](../pipelines.md) ·
[Execution context](../../core/context.md)
