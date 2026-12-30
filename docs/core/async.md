# Async callers and thread handoff

The handlers are synchronous. An async host can use the bus's async interface to run them on its configured workers and keep the event loop responsive. Size the worker budget alongside database and HTTP connection pools. Waiting for a worker, waiting on a dependency and waiting for a reply have different time budgets.

## What happens while a handler waits?

A slow synchronous repository call occupies the thread that runs it. On an event loop that would also delay unrelated requests. Moving execution to a worker lets the loop accept other work, but the worker remains occupied. Size the worker pool against the database connection pool and carry the [execution context](context.md) when handing work to another thread.

Crossing a thread requires handing off the scope used by the execution. A caller that stops waiting does not necessarily stop work already running on a worker. For a write, define how to identify or recover the result after cancellation or timeout.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### Calling a bus from async code

```python
import asyncio
import threading

from sincpro_framework import DataTransferObject, Feature, UseFramework

billing = UseFramework("billing-threads", log_after_execution=False)


class CommandIssue(DataTransferObject):
    total: int


class Issued(DataTransferObject):
    total: int
    thread: str


@billing.feature(CommandIssue)
class Issue(Feature):
    def execute(self, dto: CommandIssue) -> Issued:
        return Issued(total=dto.total, thread=threading.current_thread().name)


async def issue_three() -> list[Issued]:
    async_bus = billing.get_async_bus()
    async with asyncio.TaskGroup() as group:
        tasks = [group.create_task(async_bus(CommandIssue(total=n), Issued)) for n in range(3)]
    return [task.result() for task in tasks]


issued = asyncio.run(issue_three())
assert [one.total for one in issued] == [0, 1, 2]
assert all(one.thread.startswith("sincpro-async") for one in issued)
```

### How many at once

```python
from sincpro_framework.settings import framework_settings

assert framework_settings.async_threads >= 1      # 40 unless SINCPRO_FRAMEWORK_ASYNC_THREADS says otherwise
```

```python
sandbox = UseFramework("sandbox-threads", log_after_execution=False, async_threads=2)


@sandbox.feature(CommandIssue)
class IssueInTheSandbox(Feature):
    def execute(self, dto: CommandIssue) -> Issued:
        return Issued(total=dto.total, thread=threading.current_thread().name)


in_the_sandbox = asyncio.run(sandbox.get_async_bus()(CommandIssue(total=1), Issued))
in_billing = asyncio.run(billing.get_async_bus()(CommandIssue(total=1), Issued))
assert in_the_sandbox.thread.startswith("sincpro-async-sandbox-threads")
assert not in_billing.thread.startswith("sincpro-async-sandbox-threads")
```

### When the caller stops waiting

```python
import time

started = threading.Event()
stopped_at: list[int] = []


class CommandExport(DataTransferObject):
    pages: int


@billing.feature(CommandExport)
class Export(Feature):
    def execute(self, dto: CommandExport) -> None:
        started.set()
        for page in range(dto.pages):
            if self.context.cancelled:
                stopped_at.append(page)
                return
            time.sleep(0.01)


async def cancel_the_export() -> None:
    export = asyncio.create_task(billing.get_async_bus()(CommandExport(pages=500)))
    await asyncio.to_thread(started.wait, 2)
    export.cancel()
    try:
        await export
    except asyncio.CancelledError:
        pass


asyncio.run(cancel_the_export())
deadline = time.monotonic() + 3
while not stopped_at and time.monotonic() < deadline:
    time.sleep(0.01)
assert stopped_at and stopped_at[0] < 500
```
