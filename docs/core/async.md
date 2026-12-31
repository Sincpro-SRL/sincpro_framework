# Async callers and thread handoff

A use case is synchronous: its code waits for the database as any other function does. An asynchronous
server calls it without stopping, because the bus runs it on threads of its own. And a use case that
wants several things at once hands them to threads that know who is asking. This page is about both
doors.

## The problem: one slow report stops everybody

The API is asynchronous and answers a thousand requests with one thread. Somebody adds a report that takes
eight seconds of SQL and writes it as `async def`, with a synchronous database client inside. During
those eight seconds the thread does nothing else, and nobody else gets an answer. In another module, five
threads read the pages of a catalog. They are fast, and they save every page with no tenant: a thread
begins with nothing of who started it.

## The engineering concept

- An event loop runs one thing at a time and changes from one to another when they wait. Something that
  waits without telling it stops them all. Python's answer is
  [to run it in a thread](https://docs.python.org/3/library/asyncio-task.html#running-in-threads).
- What belongs to a request lives in a [context variable](https://docs.python.org/3/library/contextvars.html).
  A task of asyncio copies it. A thread does not.
- Threads in separate groups, so that one that is full does not take the others with it, are *bulkheads*
  (Nygard, *Release It!*).

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| Everything `async`, down to the database driver | One thread, thousands of calls that wait | The most for calls that only wait. Every library has to be asynchronous, and one that is not stops the loop |
| FastAPI with `def` routes | Runs each one in a pool of threads | Works by itself. The pool is one for all, and what was set in the context of one thread is not in the next |
| Virtual threads (Java), goroutines (Go) | The runtime changes from one to another | The code is synchronous and nothing stops. Python has no such thing |
| Processes | One per task | For work of the processor. Each has its own memory |

## How Sincpro does it, and why

- **There is one kind of use case.** `execute` is synchronous everywhere, so the same one serves a cron, a
  script and an asynchronous server, and its tests need no loop.
- **The doors are asynchronous.** REST, JSON-RPC, MCP, a queue and `get_async_bus()` hand each call to the
  threads of the bus, and the loop goes on.
- **A slow context waits on its own.** The process has forty threads for all of them, or a bus has some of
  its own: `BoundedContext("reports", async_threads=8)`.
- **A thread is handed who asked.** `ContextExecutor`, `ContextThread` and `in_context` give each task the
  context of who submitted it, the same on every build of Python.
- **Stopping is a question, not an order.** A thread cannot be stopped from outside. When the caller goes
  away, `self.context.cancelled` says so, and the use case stops where it is safe to.

```mermaid
sequenceDiagram
    participant EventLoop as Event loop
    participant Pool as Threads of the bus
    participant UseCase as execute
    EventLoop->>Pool: await billing(CommandExport), with a copy of the context
    Note over EventLoop: goes on with other requests
    Pool->>UseCase: execute(dto)
    UseCase->>UseCase: page 1, page 2, …
    EventLoop-->>Pool: the client left
    UseCase->>UseCase: self.context.cancelled? stop here
    UseCase-->>Pool: returns
```

## Executable example

### From asynchronous code

```python
import asyncio
import threading

from sincpro_framework import ApplicationService, DataTransferObject, Feature, BoundedContext

billing = BoundedContext("billing-threads", log_after_execution=False)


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
    async_bus = billing.get_async_bus()               # one, for as many calls as there are
    async with asyncio.TaskGroup() as group:
        tasks = [
            group.create_task(async_bus(CommandIssue(total=number), Issued)) for number in range(3)
        ]
    return [task.result() for task in tasks]


issued = asyncio.run(issue_three())
assert [one.total for one in issued] == [0, 1, 2]
assert all(one.thread.startswith("sincpro-async") for one in issued)
```

### Threads of its own for one context

```python
sandbox = BoundedContext("sandbox-threads", log_after_execution=False, async_threads=2)


@sandbox.feature(CommandIssue)
class IssueInTheSandbox(Feature):
    def execute(self, dto: CommandIssue) -> Issued:
        return Issued(total=dto.total, thread=threading.current_thread().name)


in_the_sandbox = asyncio.run(sandbox.get_async_bus()(CommandIssue(total=1), Issued))
in_billing = asyncio.run(billing.get_async_bus()(CommandIssue(total=1), Issued))
assert in_the_sandbox.thread.startswith("sincpro-async-sandbox-threads")
assert not in_billing.thread.startswith("sincpro-async-sandbox-threads")
```

### Several at once, from inside a use case

```python
from concurrent.futures import ThreadPoolExecutor

from sincpro_framework.context import ContextExecutor, in_context


class CommandReadPage(DataTransferObject):
    number: int


class CommandReadCatalog(DataTransferObject):
    pages: int


class ResponseCatalog(DataTransferObject):
    read_for: list[str]


catalog = BoundedContext("catalog-threads", log_after_execution=False)


@catalog.feature(CommandReadPage)
class ReadPage(Feature):
    def execute(self, dto: CommandReadPage) -> str:
        return self.context.get("tenant_id", "nobody")


@catalog.app_service(CommandReadCatalog)
class ReadCatalog(ApplicationService):
    def execute(self, dto: CommandReadCatalog) -> ResponseCatalog:
        pages = [CommandReadPage(number=number) for number in range(dto.pages)]
        with ContextExecutor(max_workers=3) as pool:
            return ResponseCatalog(read_for=list(pool.map(self.feature_bus.execute, pages)))


with catalog.context({"tenant_id": "acme"}):
    assert catalog(CommandReadCatalog(pages=4), ResponseCatalog).read_for == ["acme"] * 4
    of_acme = in_context(catalog)                      # one function, for a pool you already have

with ThreadPoolExecutor(max_workers=2) as existing_pool:
    assert existing_pool.submit(of_acme, CommandReadPage(number=1)).result() == "acme"
```

### When whoever asked is not waiting any more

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

## Reference

### Asynchronous code calls a bus

| Name | What it does |
|---|---|
| `await billing.get_async_bus()(dto, Response)` | Runs it on the threads of the bus. Ask for it once and share it |
| `BoundedContext("reports", async_threads=8)` | Threads of its own for this bounded context |
| `SINCPRO_FRAMEWORK_ASYNC_THREADS` | How many the process has for the rest: 40 |
| `self.context.cancelled` | Whether whoever asked stopped waiting |

REST, JSON-RPC, MCP and the queue use these threads by themselves. A direct
call, `billing(dto)`, a cron and gRPC do not: they already are on a thread that may wait.

### Code hands work to other threads (`sincpro_framework.context`)

| Name | What it gives each task |
|---|---|
| `ContextExecutor(max_workers=)` | A `ThreadPoolExecutor` whose tasks run in the context of who submitted them |
| `ContextThread(target=)` | A thread that starts in the context of who created it |
| `in_context(function)` | The function, run in the context it was wrapped in, by any number of threads at once |

| Runs in | Has the context |
|---|---|
| A task of asyncio, `asyncio.to_thread` | Yes, by itself |
| A plain `ThreadPoolExecutor`, a plain `threading.Thread`, `loop.run_in_executor` | No, on the usual build of Python |

### How many threads

Each call that waits for the database holds a thread and a connection. More threads than connections only
move the queue from one place to the other, so give both the same number, and a context that is slow its
own.

## What it does not do

- **It makes nothing parallel for the processor.** The threads of the usual Python take turns to compute.
  Work of that kind goes to another process: a [queue](../entrypoints/queue.md), a
  [cron](../entrypoints/cron.md).
- **A write is not undone by who left.** Cancelling stops the waiting. What was committed stays, and the
  caller finds out with its [idempotency key](../application_components/reliability/idempotency.md).
- **A thread is outside of the transaction.** It opens its own unit of work, so what it writes is not
  undone with the rest: [transactions](persistence/transactions.md).
- **It puts no limit of time on a use case.** The timeout belongs to what it waits for.

[Async bus](../../sincpro_framework/aio/) ·
[Threads](../../sincpro_framework/context/entrypoint/threads.py) ·
[Tests of a pool](../../tests/context/test_a_pool_of_the_project.py) · [Context](context.md)
