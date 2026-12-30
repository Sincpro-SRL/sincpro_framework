# Invoke operations on a schedule

A cron registers a trigger for work owned by one or more bounded contexts. The scheduler invokes the operation and records the run according to its configured mechanism. Timing and persistence belong to the trigger, while the Feature still owns its domain behavior.

## A clock tick is a trigger

If two replicas both observe midnight, both can decide that a job is due. The schedule defines when work is eligible. Shared run coordination and the operation’s retry behavior determine what happens when multiple attempts target the same logical run. Include the scheduled period when identifying a business effect that may be retried.

When several replicas can schedule the same tick, verify which shared run store arbitrates it. Define replay behavior and recoverable effects if the process stops after it claimed a tick.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### The buses it orchestrates

```python
from datetime import UTC, datetime, timedelta

from sincpro_framework import DataTransferObject, Feature, UseFramework


class QueryPending(DataTransferObject):
    day: datetime


class ResponsePending(DataTransferObject):
    transactions: list[str]


class CommandIssueInvoice(DataTransferObject):
    transaction_id: str


cybersource = UseFramework("cybersource", log_after_execution=False)
siat_soap_sdk = UseFramework("siat-soap-sdk", log_after_execution=False)
issued: list[tuple[str, str]] = []


@cybersource.feature(QueryPending)
class Pending(Feature):
    def execute(self, dto: QueryPending) -> ResponsePending:
        return ResponsePending(transactions=["tx-1", "tx-2"])


@siat_soap_sdk.feature(CommandIssueInvoice)
class IssueInvoice(Feature):
    def execute(self, dto: CommandIssueInvoice) -> None:
        issued.append((dto.transaction_id, self.context["cron"]))
```

### A registry per bounded context, a class per cron

```python
from sincpro_framework.entrypoints.adapters.cron import (
    Cron as _Cron,
    Crons,
    Missed,
    Overlap,
    Tick,
)


class CronDependencyContextType:                             # dependencies.py
    cybersource: UseFramework
    siat_soap_sdk: UseFramework


class Cron(_Cron, CronDependencyContextType):                # framework.py
    """Base cron of this bounded context — typed dependencies included."""


cron_payments = Crons[CronDependencyContextType]("cron-payments")   # its logger and trace identity
cron_payments.add_dependency("cybersource", cybersource)            # the real buses, by their name
cron_payments.add_dependency("siat_soap_sdk", siat_soap_sdk)


@cron_payments.cron(
    "0 2 * * *",
    timezone="America/La_Paz",
    overlap=Overlap.SKIP,            # the previous run still going: skip this tick
    missed=Missed.RUN_LATEST,        # ticks missed while down: run only the latest
    missed_window=timedelta(days=1),
)
class ReconcileTransactions(Cron):
    def run(self, tick: Tick) -> None:
        pending = self.cybersource(QueryPending(day=tick.scheduled_for), ResponsePending)
        for transaction in pending.transactions:
            if tick.once(transaction):                      # this one, once per tick
                self.siat_soap_sdk(CommandIssueInvoice(transaction_id=transaction))
```

### Run them

```python
from sincpro_framework.entrypoints.adapters.cron import CronGateway, CronProcess


def build_crons() -> CronGateway:        # a module-level function: it runs in the child
    return CronGateway([cron_payments])


# crons = CronProcess(build_crons).start()      at service startup
# crons.stop()                                   at shutdown: finishes the runs in progress
```

The crons end with their service, however it ends, and the runs in progress finish first:

| The service | Its crons |
|---|---|
| calls `stop()` | Look no more, finish and exit; terminated after `timeout` |
| gets a Ctrl+C in a terminal, which signals both | Ignore it: the service is who stops them |
| is killed: out of memory, `kill -9` | Notice it is gone, finish and exit. The service started again finds none running |
| outlives them: the crons were killed | `is_alive()` answers `False`, `stop()` returns at once and `start()` spawns new ones |

```python
from sincpro_framework.entrypoints.adapters.cron import RunOutcome
from sincpro_framework.entrypoints.adapters.cron.adapters.in_memory_runs import InMemoryRuns
from sincpro_framework.test_environment.unit import ManualClock

clock = ManualClock(datetime(2026, 9, 26, 5, 59, tzinfo=UTC))       # 01:59 in La Paz
gateway = CronGateway([cron_payments], clock=clock, runs=InMemoryRuns())
gateway.run()

clock.advance(minutes=2)                                             # 02:01 in La Paz
gateway.wait()

assert issued == [("tx-1", "cron-payments.ReconcileTransactions"), ("tx-2", "cron-payments.ReconcileTransactions")]
assert gateway.status()["cron-payments.ReconcileTransactions"].last_run.outcome == RunOutcome.SUCCEEDED
```

### Seeing it

```python
plan = gateway.plan(until=datetime(2026, 9, 29, tzinfo=UTC))
assert [tick.day for _, tick in plan] == [27, 28]              # the next ticks, before they run

status = gateway.status()["cron-payments.ReconcileTransactions"]
assert status.last_success is not None and status.next_tick.day == 27
```

### Replacing one, switching one off, running one now

```python
extended = Crons("cron-extended")
extended.add_dependency("reconciled", [])


@extended.cron("0 2 * * *", timezone="UTC")
class Reconcile(_Cron):
    reconciled: list

    def run(self, tick: Tick) -> None:
        self.reconciled.append("ledger")


@extended.cron("0 3 * * *", timezone="UTC", replaces=Reconcile)
class ReconcileWithTheBank(_Cron):
    reconciled: list

    def run(self, tick: Tick) -> None:
        self.reconciled.append("bank")


manual = CronGateway([extended], clock=ManualClock(datetime(2026, 9, 27, tzinfo=UTC)))
assert manual.run_now(ReconcileWithTheBank) == RunOutcome.SUCCEEDED
assert list(manual.status()) == ["cron-extended.Reconcile"]  # the replaced one's name and history
```
