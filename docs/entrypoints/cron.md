# Invoke operations on a schedule

A cron is a clock that calls use cases: every night at two, every fifteen minutes. It is one more way
in, as a route or a queue is. The class says when it runs and which use cases it calls; the use cases
do the work, and never learn that a clock called them. Several replicas can look at the same clock, and
each tick runs once.

## The problem: midnight on three replicas

Every night the payments of the day have to be reconciled and invoiced. The function lives in a thread of the
web service, and it works until the service grows to three replicas: at midnight the three of them
invoice the same payments. Somebody moves it to the `crontab` of one server, and then a deployment at
11:59 leaves a day without invoices and nobody is told. The night that has twice as many payments as
usual, the run takes more than a day and the next one starts on top of it.

## The engineering concept

- A schedule is written as in [crontab](https://pubs.opengroup.org/onlinepubs/9799919799/utilities/crontab.html):
  minute, hour, day of the month, month and day of the week.
- What makes it dependable are three questions that the expression does not answer: who runs each tick,
  what happens while the last run has not finished, and what happens to the ticks that nobody was there
  to run. Kubernetes asks them as `concurrencyPolicy` and `startingDeadlineSeconds` of a
  [CronJob](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/).

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| `crontab` of a server | The operating system starts a program | Nothing to install. One machine, and what it missed is lost |
| Kubernetes `CronJob` | A container per run | Overlap and lateness are declared. A process from nothing at each tick, and a container per job |
| [Celery beat](https://docs.celeryq.dev/en/stable/userguide/periodic-tasks.html) | A process that puts tasks in a queue | Needs a broker and workers. Two of them put each task twice |
| Scheduled actions of Odoo | Rows of a table that the workers claim | Editable from a screen. What they run is a method of a model |

## How Sincpro does it, and why

- **A cron orchestrates, a use case does.** `run` calls the buses that were given to it, each with its
  permissions, its trace and its transaction. The same use case is still a route or a tool.
- **A tick runs once, on any number of replicas.** Before running, each replica claims the tick in a
  shared record, and only the first one gets it. `tick.once(key)` claims a step in the same way, so a
  run that is started again does not invoice the same payment twice.
- **Overlap and lateness are said, with a safe default.** While the last run goes on, the tick is
  skipped. After an outage only the latest tick runs, unless the cron says that all of them do, or none.
- **An hour is somewhere.** An expression needs its timezone. The hour that does not exist when the clock
  goes forward runs after the gap, and the one that happens twice runs once.
- **A process of its own.** `CronProcess` starts one beside the service and ends with it, however it
  ends, finishing what was running. A night of invoices takes neither the threads nor the memory of the
  requests.
- **A failure is told once.** It is logged, reported and recorded, and the next tick runs anyway.

```mermaid
sequenceDiagram
    participant A as Replica A
    participant Runs as Record of runs (shared)
    participant B as Replica B
    participant Bus as payments, invoicing
    A->>Runs: claim reconcile, 02:00
    B->>Runs: claim reconcile, 02:00
    Runs-->>A: yours
    Runs-->>B: taken
    loop each payment
        A->>Runs: once(payment)
        A->>Bus: CommandIssueInvoice(payment)
    end
    A->>Runs: finished, succeeded
```

## Executable example

### The use cases it calls

```python
from datetime import UTC, datetime, timedelta

from sincpro_framework import DataTransferObject, Feature, ReadOnly, BoundedContext


class QueryPending(ReadOnly):
    day: datetime


class ResponsePending(DataTransferObject):
    payments: list[str]


class CommandIssueInvoice(DataTransferObject):
    payment_id: str


payments = BoundedContext("payments", log_after_execution=False)
invoicing = BoundedContext("invoicing", log_after_execution=False)
issued: list[tuple[str, str]] = []


@payments.feature(QueryPending)
class Pending(Feature):
    def execute(self, dto: QueryPending) -> ResponsePending:
        return ResponsePending(payments=["p-1", "p-2"])


@invoicing.feature(CommandIssueInvoice)
class IssueInvoice(Feature):
    def execute(self, dto: CommandIssueInvoice) -> None:
        issued.append((dto.payment_id, self.context["cron"]))
```

### A class per cron

The crons of a bounded context share a registry, as its use cases share a bus. What a cron calls is
injected by its name.

```python
from sincpro_framework.entrypoints.adapters.cron import Cron, Crons, Missed, Overlap, Tick


class NightlyDependencies:
    payments: BoundedContext
    invoicing: BoundedContext


nightly = Crons[NightlyDependencies]("nightly")             # its name in the logs and the traces
nightly.add_dependency("payments", payments)
nightly.add_dependency("invoicing", invoicing)


@nightly.cron(
    "0 2 * * *",
    timezone="America/La_Paz",
    overlap=Overlap.SKIP,            # the last run goes on: this tick is skipped
    missed=Missed.RUN_LATEST,        # ticks nobody ran: only the latest
    missed_window=timedelta(days=1),
)
class ReconcilePayments(Cron, NightlyDependencies):
    def run(self, tick: Tick) -> None:
        pending = self.payments(QueryPending(day=tick.scheduled_for), ResponsePending)
        for payment in pending.payments:
            if tick.once(payment):                          # this one, once per tick
                self.invoicing(CommandIssueInvoice(payment_id=payment))
```

### Run them beside the service

```python
from sincpro_framework.entrypoints.adapters.cron import CronGateway, CronProcess


def build_crons() -> CronGateway:        # at module level: the new process imports it
    return CronGateway([nightly])


# crons = CronProcess(build_crons).start()      when the service starts
# crons.stop()                                   when it stops: what was running finishes
```

On several replicas, give the gateway a record they share:
`CronGateway([nightly], runs=KeyValueRuns(RedisKeyValue(redis)))`.

### Prove it without waiting for the night

```python
from sincpro_framework.entrypoints.adapters.cron import RunOutcome
from sincpro_framework.entrypoints.adapters.cron.adapters.in_memory_runs import InMemoryRuns
from sincpro_framework.test_environment.unit import ManualClock

clock = ManualClock(datetime(2026, 9, 26, 5, 59, tzinfo=UTC))       # 01:59 in La Paz
gateway = CronGateway([nightly], clock=clock, runs=InMemoryRuns())
gateway.run()

plan = gateway.plan(until=datetime(2026, 9, 28, 12, tzinfo=UTC))
assert [moment.day for _, moment in plan] == [26, 27, 28]           # what will run, before it does

clock.advance(minutes=2)                                             # 02:01 in La Paz
gateway.wait()

assert issued == [("p-1", "nightly.ReconcilePayments"), ("p-2", "nightly.ReconcilePayments")]
status = gateway.status()["nightly.ReconcilePayments"]
assert status.last_run is not None and status.last_run.outcome is RunOutcome.SUCCEEDED
assert status.next_tick.day == 27
```

### Replace one, and run one now

A module that comes later can take the place of a cron. The name and the history of runs go on.

```python
extended = Crons("extended")
extended.add_dependency("reconciled", [])


class Reconciling(Cron):
    reconciled: list[str]


@extended.cron("0 2 * * *", timezone="UTC")
class Reconcile(Reconciling):
    def run(self, tick: Tick) -> None:
        self.reconciled.append("ledger")


@extended.cron("0 3 * * *", timezone="UTC", replaces=Reconcile)
class ReconcileWithTheBank(Reconciling):
    def run(self, tick: Tick) -> None:
        self.reconciled.append("bank")


manual = CronGateway([extended], clock=ManualClock(datetime(2026, 9, 27, tzinfo=UTC)))
assert manual.run_now(ReconcileWithTheBank) is RunOutcome.SUCCEEDED
assert list(manual.status()) == ["extended.Reconcile"]
```

## Reference

### `@crons.cron(…)`

| Option | Default | Effect |
|---|---|---|
| `"0 2 * * *"`, `timezone=` | | Five fields, with `*`, lists, ranges, steps and names (`MON-FRI`). The timezone is required |
| `every=timedelta(minutes=15)` | | Instead of an expression: at :00, :15, :30 and :45, the same ticks on every replica |
| `overlap=` | `Overlap.SKIP` | While the last run goes on: skip this tick, or run both with `ALLOW` |
| `missed=` | `Missed.RUN_LATEST` | The ticks nobody ran: only the latest, every one with `RUN_ALL`, none with `SKIP` |
| `missed_window=` | one day | A tick older than this never runs |
| `stale_after=` | one hour | A run that never finished is given up for dead, and holds the cron no more |
| `name=` | `<registry>.<Class>` | Its name in the runs, the logs and the status |
| `replaces=` | | The cron whose place it takes, with its name and its history |

### The registry and the gateway

| Name | What it does |
|---|---|
| `Crons("nightly")` | The crons of a bounded context. Closed once a gateway builds it. The type of its dependencies goes in brackets, as in a bus |
| `.add_dependency(name, value)` | Given to every cron as `self.<name>`. One that a cron declares and nobody added is refused when it is built |
| `.without(CronClass)` | Switches one off |
| `Cron.run(tick)` | What happens at each tick. One instance serves every tick: keep nothing on `self` |
| `Tick` | `cron`, `scheduled_for`, `once(key)` |
| `CronGateway([crons, …], runs=, workers=, look_every=, jitter=, clock=)` | Runs what is due. It looks every five seconds; `workers` is the most that run at once |
| `.run()`, `.stop()`, `.wait()` | Look until stopped; stop looking and finish; wait for what is running |
| `.run_now(CronClass)` | This one now, recorded as any other |
| `.plan(until)`, `.status()` | What will run; the last run, the last that went well and the next tick |
| `interaction_sweeps(billing)` | One registry more: the sweep of each [interaction](../application_components/interactions.md) the bus has |

| Record of runs | For |
|---|---|
| `InMemoryRuns()` | One process, and tests. The default |
| `KeyValueRuns(store, retention=timedelta(days=30))` | Every replica over one Redis, Valkey, Memcached or DynamoDB |
| A `CronRuns` of the project's | `claim`, `finish`, `running`, `last` and `last_success` |

### Its process

| The service | Its crons |
|---|---|
| calls `stop()` | Look no more, finish and exit; terminated after `timeout` |
| gets a Ctrl+C in a terminal, which signals both | Ignore it: the service is who stops them |
| is killed: out of memory, `kill -9` | Notice it is gone, finish and exit. The service started again finds none running |
| outlives them: the crons were killed | `is_alive()` answers `False`, `stop()` returns at once and `start()` begins new ones |

A deployment that is only crons calls `CronGateway(…).run()`, with no other process.

## What it does not do

- **It does not repeat a run that failed.** The next tick runs. What has to be tried again is a
  [message](queue.md), or a use case that finds what is still pending, as the example does.
- **`once` is at most once.** A step that fails after being claimed is not repeated by the same tick. The
  effect itself is protected by its own
  [idempotency](../application_components/reliability/idempotency.md).
- **It has no seconds.** The clock looks every five; for a loop that never rests, use a
  [worker](workers.md).
- **It is not edited from a screen.** The schedule is code, and moves with a deployment. A sequence of
  steps that a person starts and follows is a [pipeline](../application_components/pipelines.md).

[Gateway](../../sincpro_framework/entrypoints/adapters/cron/entrypoint/gateway.py) ·
[Schedules](../../sincpro_framework/entrypoints/adapters/cron/domain/schedule.py) ·
[Tests](../../tests/entrypoints/adapters/cron/test_crons.py) · [Workers](workers.md) ·
[Entrypoints](README.md)
