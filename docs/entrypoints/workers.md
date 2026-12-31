# Workers and process lifecycle

A worker is the OS process a deployment runs when nobody is sending a request: the crons on the
clock, the sweep that hands on undelivered events, the poll that picks up rows another service
wrote. `Process` keeps that program alive and stops it cleanly. Each thing it runs is a loop;
each loop ends in an execution of a bus.

## The problem: the rollout that stopped the sweep halfway

Billing runs one worker deployment with two jobs: a cron that closes expired quotes at 02:00, and
a sweep every thirty seconds that hands on [invoice events](../application_components/events.md)
the commit path left unstamped. A rollout sends SIGTERM to the worker pod.

- **Killed mid-pass.** A process that exits on the signal abandons the sweep after the broker
  accepted three events and before their stamps committed.
- **One loop takes the others down.** A sweep that raises on a database restart ends the process,
  and the cron stops with it.
- **Two replicas, one job.** Scaling the worker to two pods doubles every poll. Without a claim,
  both replicas hand on the same events.

The question is not whether a loop stops, but which component owns the work in flight when it
does, and who completes it.

## The engineering concept

The [Twelve-Factor App](https://12factor.net/processes) runs work as stateless processes and asks
them to be **disposable** ([disposability](https://12factor.net/disposability)): fast to start,
and graceful on SIGTERM, returning in-flight work to where another process finds it. Kubernetes
sends SIGTERM, waits the pod's grace period, then sends SIGKILL
([pod termination](https://kubernetes.io/docs/concepts/workloads/pods/pod-lifecycle/)).

A loop that asks a source for work on an interval is a
[Polling Consumer](https://www.enterpriseintegrationpatterns.com/patterns/messaging/PollingConsumer.html)
(Hohpe & Woolf). Its counterpart, the event-driven consumer a broker pushes to, is the
[queue entrypoint](queue.md).

## How the industry solves it, and the alternatives

| Approach | How it works | Trade-off |
|---|---|---|
| [Celery worker](https://docs.celeryq.dev/en/stable/userguide/workers.html) | A broker-fed pool; on shutdown it finishes the tasks it is executing | Every job becomes a task message; a schedule needs Celery beat beside it |
| [Kubernetes CronJob](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/) | A new pod per scheduled run | Isolation per run; a cold start per tick, and nothing for sub-minute polls |
| In-process scheduler ([APScheduler](https://apscheduler.readthedocs.io/en/stable/)) | Jobs scheduled inside a web server's process | No extra deployment; jobs share the server's lifecycle and scale with its replicas |
| Broker runner ([`faststream run`](https://faststream.ag2.ai/latest/getting-started/cli/)) | The broker's program keeps the consumers alive | Right for pushed messages; it does not run clocks or polls |

## How Sincpro does it, where it differs, and why

- **One process, several loops.** `Process(*loops).run()` is the last line of a worker program,
  the way `uvicorn.run` is a server's. Each loop runs on its own non-daemon thread named after
  its class.
- **A loop is two methods.** Anything with `run` (blocks) and `stop` (makes `run` return, called
  from another thread) is a `Loop`. `CronGateway` is one, `Poll` is one, and a class of the
  project is one.
- **`Poll` knows nothing of the work.** Every interval it calls the function it was given: a
  Command on a bus, or `PublishOnCommit.redeliver`. The first call happens at once. A call that
  raises is logged and the next interval still runs.
- **Shutdown is cooperative.** SIGINT and SIGTERM call `stop` on every loop and join every
  thread. A `Poll` interrupted in its wait returns at once; a call in progress finishes first.
  `CronGateway.stop` starts nothing new and waits for the runs in progress. No thread is killed.
- **One loop failing never stops the others.** What a loop raises out of `run` is logged on its
  thread; the process keeps the other loops running until `stop`.
- **What the process does not run.** Broker consumers run under `faststream run` or a Lambda
  handler. Servers are their own program. A `Publisher` forwarding thread starts with its first
  message in whatever process publishes. A one-off job is a Command; a row the product runs
  later is the product's table.

The reasoning: a worker deployment reads as a list of what it runs, with nothing hidden in the
framework. Keeping the pass a plain function leaves claiming, retrying and idempotency to
the component that owns the work (the cron's run store, the inbox, the event table), where each
is already defined.

### Who owns the work in flight

A stop request reaches a loop at a point the loop does not choose. The owner of the in-flight
work decides what happens next:

| Work in flight | On a clean stop | On SIGKILL after the grace period |
|---|---|---|
| A `Poll` calling `redeliver` | The call finishes and commits its stamps | Its transaction never commits: claims, `handed_at` notes and stamps roll back, and the next sweep hands those events on again; consumers discard copies by event id |
| A cron run | `CronGateway.stop` waits for it | The [cron run store](cron.md) records what was claimed; the trigger's replay rules apply |
| A broker delivery | Not this process: `faststream run` settles it | Never acknowledged: the broker redelivers it, and the [inbox](queue.md#inbox) claim holds until `in_progress_for` |

Size the platform's grace period above the longest pass, or the clean column never applies.
When several replicas run the same `Poll`, the pass claims its work: `redeliver` claims rows with
`FOR UPDATE SKIP LOCKED`, and a pass over other work takes a [lease](../application_components/reliability/leases.md)
or a row lock of its own.

```mermaid
sequenceDiagram
    participant K as Kubernetes
    participant P as Process (main thread)
    participant L as Poll thread
    participant C as CronGateway thread
    K->>P: SIGTERM
    P->>L: stop()
    P->>C: stop()
    Note over L: wait interrupted, or the call in progress finishes
    Note over C: starts nothing new, waits for its running crons
    L-->>P: run returns, thread joined
    C-->>P: run returns, thread joined
    P-->>K: process exits before the grace period ends
```

## Executable example

A worker with two loops: a `Poll` that sweeps undelivered events and survives a failing pass,
and a loop written by the project. A test runs the process off the main thread with
`handle_signals=False` and stops it itself.

```python
import threading
from dataclasses import dataclass
from datetime import timedelta

from sincpro_framework import Feature, BoundedContext
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import DeliverableEventMixin, DomainEvent
from sincpro_framework.ddd.entity import utc_now
from sincpro_framework.ddd.repositories import PublishOnCommit
from sincpro_framework.entrypoints import Poll, Process
from sincpro_framework.event_driven import Publisher, Subscriber
from sincpro_framework.event_driven.adapters.sync_queue import SyncQueue


@dataclass(kw_only=True)
class QuoteExpired(DeliverableEventMixin, DomainEvent):
    name = "sales.quote.v1.expired"


sales = BoundedContext("sales", log_after_execution=False)
expired: list[str] = []


@sales.feature(QuoteExpired)
class ReleaseStock(Feature):
    def execute(self, dto: QuoteExpired) -> None:
        expired.append(dto.entity_id)


publishing = PublishOnCommit(Publisher(SyncQueue(Subscriber(sales))))
repository = MemoryRepository(publish_on_commit=publishing)
repository.add(
    QuoteExpired(entity_type="Quote", entity_id="Q-7", created_at=utc_now() - timedelta(minutes=5))
)                                                        # left unstamped by a stopped process

passes: list[int] = []
swept = threading.Event()


def sweep() -> None:
    if not passes:
        passes.append(0)
        raise ConnectionError("the database is restarting")   # logged; the next pass runs
    passes.append(publishing.redeliver(repository, QuoteExpired))
    swept.set()
```

```python
class Heartbeat:
    """A loop of the project's own: `run` blocks, `stop` makes it return."""

    def __init__(self) -> None:
        self.stopped = threading.Event()
        self.beats = 0

    def run(self) -> None:
        while not self.stopped.wait(0.01):
            self.beats += 1

    def stop(self) -> None:
        self.stopped.set()


heartbeat = Heartbeat()
worker = Process(Poll(timedelta(milliseconds=20), sweep), heartbeat)
running = threading.Thread(target=worker.run, args=(False,))
running.start()

assert swept.wait(5)
worker.stop()                                            # what SIGTERM calls
running.join(5)

assert not running.is_alive()
assert passes == [0, 1]                                  # the failing pass did not end the loop
assert expired == ["Q-7"]
assert heartbeat.stopped.is_set()
```

## Reference

| Name | Behaviour |
|---|---|
| `Process(*loops)` | `sincpro_framework.entrypoints`; refuses zero loops (`ValueError`) |
| `process.run(handle_signals=True)` | Arms SIGINT and SIGTERM (main thread only), starts one non-daemon thread per loop, blocks until stopped, restores the previous signal handlers |
| `process.stop()` | Calls every loop's `stop` and joins every thread; a second call only joins |
| `Poll(every, tick)` | Calls `tick()` at once, then every `every`; a zero or negative interval is refused (`ValueError`) |
| `poll.run()`, `poll.stop()` | A `tick` that raises is logged and the loop goes on; `stop` wakes the wait and returns once the current `tick` returns |
| `Loop` | The protocol: `run()` blocks, `stop()` signals it to return |
| `CronGateway` | A `Loop` over the crons' clock; `stop` waits for the runs in progress ([cron](cron.md)) |

## What it does not do, and known limits

- **No forced stop.** A pass that never returns keeps the process alive until the platform sends
  SIGKILL. A pass that respects shutdown checks its own deadline.
- **No restart of a loop.** A loop whose `run` raises is logged; a loop that returns or raises
  stays down until the process restarts, and the other loops keep running.
- **No coordination between replicas.** Every replica runs every `Poll`; the pass claims its
  work.
- **No signal handling off the main thread.** `run()` with signals must be called from the main
  thread; elsewhere pass `handle_signals=False` and call `stop`.
- **No broker consumption.** `faststream run` and the AWS Lambda handler run the [queue
  entrypoint](queue.md).

[Worker implementation](../../sincpro_framework/entrypoints/entrypoint/workers.py) ·
[Worker tests](../../tests/entrypoints/test_workers.py) · [Cron](cron.md) · [Queue](queue.md) ·
[Events and redelivery](../application_components/events.md#redeliver)
