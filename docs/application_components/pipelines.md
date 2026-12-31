# Pipelines

A pipeline is a use case that is the order of other use cases. The order is written as a list, and each run is saved
step by step. One that stopped goes on from there, one that needs a decision waits for it, and anybody can see how
far it got.

## The problem: the nightly run that charged twice

Every night billing collects what is due, charges the cards and sends the invoices. Tonight the sending failed. In the
morning somebody runs it again, and the cards are charged a second time. The other way out is to read the log, find
where it stopped, and write a program for that one night that does only the rest.

Some nights it also has to wait. Above a certain amount a person approves it before anything is charged, and a
process that is asleep until nine in the morning does not survive a deployment.

## The engineering concept

- **[Process manager](https://www.enterpriseintegrationpatterns.com/patterns/messaging/ProcessManager.html)**: one
  place knows the order of the steps and how far each run got. The steps do not know each other.
- **The state lives outside of the process.** It is saved after each step, so another process, tomorrow, can go on.
- **A step can run twice.** The process may stop after charging and before writing that it charged. What repeats
  without harm is decided in the step: that is [idempotency](reliability/idempotency.md).

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| A function that calls the steps | The order is code | The simplest. When it stops, nobody knows where it was |
| Each step publishes the next, or a [chain](https://docs.celeryq.dev/en/stable/userguide/canvas.html) of Celery | A queue carries it | It survives a restart. The order is spread, and how far a run got is asked to each queue |
| [Airflow](https://airflow.apache.org/docs/apache-airflow/stable/core-concepts/overview.html) | A graph of tasks, with a scheduler, workers and a screen | Made for processes of data. It is another system to run, and the steps live there |
| [Temporal](https://docs.temporal.io/workflows), [Step Functions](https://docs.aws.amazon.com/step-functions/latest/dg/welcome.html) | Each step is durable, for months, with thousands of runs | The most complete. A server or a cloud, and the flow is written with its rules |

## How Sincpro does it, and why

- **It is an ApplicationService.** The same bus, the same permissions, the same traces. Each step is a Feature that is
  also called alone, from a screen or a test.
- **It is declared and not programmed.** `steps = [CommandCollect, CommandBill]`. Each Command is filled with the
  fields of the input that have its names, so a step needs nothing from the one before. What one leaves for the next
  is in the database.
- **The run is saved where the context is saved.** In memory, in Redis or in a table, beside the
  [drafts](drafts.md). There is no server to install.
- **The same `run_id` is the same run.** Run again it starts over, or goes on after the last step that succeeded with
  `resume = Resume.CONTINUE`.
- **Only what is worth it is retried.** `retry` looks at the [kind of failure](../core/failures.md): a service that is
  down, yes. What a rule of the business refused, never.
- **Everything is a default.** `records = False` saves nothing, and the pipeline is only the order of its steps.

```mermaid
stateDiagram-v2
    [*] --> RUNNING: the Command, with a run_id
    RUNNING --> RUNNING: each step, saved when it starts and when it ends
    RUNNING --> WAITING: Await("approval"), and the input has none
    WAITING --> RUNNING: the same run_id, with the approval
    RUNNING --> FAILED: a step answered ok=False, or raised
    FAILED --> RUNNING: the same run_id, with Resume.CONTINUE
    RUNNING --> SUCCEEDED
    SUCCEEDED --> [*]
```

## Executable example

### A recipe

```python
from sincpro_framework import ApplicationService, DataTransferObject, Feature, BoundedContext
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.plugins.pipelines import Pipeline, PipelineRuns, PipelineState, Resume, StepStatus


class CommandRunNightly(DataTransferObject):
    run_id: str
    day: str = "today"


class CommandCollect(DataTransferObject):
    run_id: str


class CommandBill(DataTransferObject):
    run_id: str
    day: str


class CommandClose(DataTransferObject):
    run_id: str
    ok: bool
    failure: str


class StepAnswer(DataTransferObject):
    ok: bool = True
    summary: str = ""


billing = BoundedContext("billing-pipelines", log_after_execution=False)
billing.store_context_in(InMemoryContexts())                  # where the runs are stored
credit = {"enough": False}
did: list[str] = []


@billing.feature(CommandCollect)
class Collect(Feature):
    def execute(self, dto: CommandCollect) -> StepAnswer:
        did.append("collect")
        return StepAnswer()


@billing.feature(CommandBill)
class Bill(Feature):
    def execute(self, dto: CommandBill) -> StepAnswer:
        did.append("bill")
        return StepAnswer() if credit["enough"] else StepAnswer(ok=False, summary="no credit")


@billing.feature(CommandClose)
class Close(Feature):
    def execute(self, dto: CommandClose) -> None:
        did.append(f"close ok={dto.ok}")


@billing.app_service(CommandRunNightly)
class RunNightly(Pipeline, ApplicationService):          # the pipeline first: its `execute` runs
    steps = [CommandCollect, CommandBill]
    always = CommandClose                                  # last, whatever happened
    resume = Resume.CONTINUE                               # the same run_id goes on where it stopped


run = billing(CommandRunNightly(run_id="2026-10-23"))

assert did == ["collect", "bill", "close ok=False"]
assert run.state is PipelineState.FAILED and run.error == "no credit"
assert [(one.command.split(".")[-1], one.status) for one in run.steps] == [
    ("CommandCollect", StepStatus.SUCCEEDED),
    ("CommandBill", StepStatus.FAILED),
    ("CommandClose", StepStatus.SUCCEEDED),
]
```

### The same run, again

```python
credit["enough"] = True
did.clear()

again = billing(CommandRunNightly(run_id="2026-10-23"))

assert did == ["bill", "close ok=True"]              # collect was done: the run goes on after it
assert again.state is PipelineState.SUCCEEDED
```

### Where the run is stored

```python
with billing.context({}):
    runs = PipelineRuns.of().find("billing-pipelines.CommandRunNightly")

assert [(one.run_id, one.state) for one in runs] == [("2026-10-23", PipelineState.SUCCEEDED)]
```

### Several recipes

```python
from enum import StrEnum


class Stage(StrEnum):
    REFINE = "refine"
    IMPLEMENT = "implement"


class CommandRunStaged(DataTransferObject):
    run_id: str
    day: str = "today"
    stage: Stage


staged = billing.fresh()                                  # a new generation of the bus, not built yet


@staged.app_service(CommandRunStaged)
class RunStaged(Pipeline, ApplicationService):
    by = "stage"                                          # the field of the input that picks
    steps = {
        Stage.REFINE: [CommandCollect],
        Stage.IMPLEMENT: [CommandCollect, CommandBill],
    }


credit["enough"] = True
did.clear()
staged(CommandRunStaged(run_id="a", stage=Stage.REFINE))

assert did == ["collect"]
```

### Retrying a step

```python
from datetime import timedelta

from sincpro_framework.exceptions import FailureKind
from sincpro_framework.infrastructure.retry import Retry


class GatewayBusy(Exception):
    failure_kind = FailureKind.UNAVAILABLE         # as every wire classifies it
    retry_after = 0                                # what the error says to wait, in seconds


busy = {"times": 2}
retrying = BoundedContext("billing-retry", log_after_execution=False)
retrying.store_context_in(InMemoryContexts())


@retrying.feature(CommandCollect)
class CollectWhenFree(Feature):
    def execute(self, dto: CommandCollect) -> StepAnswer:
        if busy["times"]:
            busy["times"] -= 1
            raise GatewayBusy("the gateway is busy")
        return StepAnswer()


@retrying.app_service(CommandRunNightly)
class RunCollect(Pipeline, ApplicationService):
    steps = [CommandCollect]
    retry = Retry(attempts=3, max_wait=timedelta(seconds=10))


collected = retrying(CommandRunNightly(run_id="r-1"))

assert collected.state is PipelineState.SUCCEEDED and collected.steps[0].attempts == 3
```

### Waiting for a decision

```python
from sincpro_framework.plugins.pipelines import Await


class CommandRunApproved(DataTransferObject):
    run_id: str
    day: str = "today"
    approval: str = ""                             # the decision the run waits for


approvals = BoundedContext("billing-approvals", log_after_execution=False)
approvals.store_context_in(InMemoryContexts())
billed: list[str] = []


@approvals.feature(CommandCollect)
class CollectOnce(Feature):
    def execute(self, dto: CommandCollect) -> StepAnswer:
        billed.append("collect")
        return StepAnswer()


@approvals.feature(CommandBill)
class BillApproved(Feature):
    def execute(self, dto: CommandBill) -> StepAnswer:
        billed.append("bill")
        return StepAnswer()


@approvals.app_service(CommandRunApproved)
class RunApproved(Pipeline, ApplicationService):
    steps = [CommandCollect, Await("approval"), CommandBill]


first = approvals(CommandRunApproved(run_id="2026-10-24"))
assert (first.state, first.waiting_for) == (PipelineState.WAITING, "approval")

then = approvals(CommandRunApproved(run_id="2026-10-24", approval="ana"))
assert then.state is PipelineState.SUCCEEDED and then.decisions == {"approval": "ana"}
assert billed == ["collect", "bill"]                # collect was not run again
```

### Reading the runs

```python
from sincpro_framework.plugins.pipelines import FindRuns, GetRun, PipelineReads, ResponseRuns


class QueryApprovedRun(GetRun[CommandRunApproved]): ...


class QueryApprovedRuns(FindRuns[CommandRunApproved]): ...


reading = approvals.fresh()


@reading.feature([QueryApprovedRun, QueryApprovedRuns])
class ApprovedRuns(PipelineReads): ...


reading(CommandRunApproved(run_id="2026-10-25"))
pending = reading(QueryApprovedRuns(state=PipelineState.WAITING), ResponseRuns)

assert [one.run_id for one in pending.runs] == ["2026-10-25"]
assert reading(QueryApprovedRun(run_id="2026-10-25")).waiting_for == "approval"
```

### One worker at a time

Two processes that receive the same night at once would charge twice. With `lease`, the second is refused before it
runs a step. The lease is renewed while the steps run, so a process that died lets it go by itself:

```python
from sincpro_framework.data_layer.store import LeaseTaken


class CommandRunAlone(DataTransferObject):
    run_id: str


alone = BoundedContext("billing-alone", log_after_execution=False)
alone.store_context_in(InMemoryContexts())
refused: list[str] = []


@alone.feature(CommandCollect)
class CollectAlone(Feature):
    def execute(self, dto: CommandCollect) -> StepAnswer:
        try:
            alone(CommandRunAlone(run_id=dto.run_id))       # another worker, the same night
        except LeaseTaken:
            refused.append(dto.run_id)
        return StepAnswer()


@alone.app_service(CommandRunAlone)
class RunAlone(Pipeline, ApplicationService):
    steps = [CommandCollect]
    lease = timedelta(minutes=2)


assert alone(CommandRunAlone(run_id="2026-10-26")).state is PipelineState.SUCCEEDED
assert refused == ["2026-10-26"]
```

## Reference

### What a pipeline declares

| Attribute | By default | What it says |
|---|---|---|
| `steps` | none | The Commands in order, and the decisions it waits for. Or a mapping, with one list for each value of `by` |
| `by` | none | The field of the input that chooses the list |
| `always` | none | A Command that runs last, whatever happened. If it has the fields `ok` and `failure`, it is told how it ended |
| `resume` | `Resume.RESTART` | What the same `run_id` does again: everything, or `CONTINUE` after the last step that succeeded |
| `retry` | none | `Retry(attempts=3, max_wait=...)`, for every step |
| `owned_by` | the company | Whose the run is, by keys of the [context](../core/context.md): the user too, or nobody |
| `lease` | none | How long a worker may be silent before its run is considered abandoned. One worker for each run |
| `records` | `True` | Whether the run is saved |

A step ends the run as failed when it raises, or when its answer has `ok=False`, with its `summary` as the reason.

### Reading the runs

| Name | What it answers |
|---|---|
| The answer of the pipeline | A `PipelineRun`: `state`, `steps` with their `status`, `attempts` and `error`, `waiting_for`, `decisions`. Override `answer` to give another one |
| `PipelineReads`, with `GetRun[Command]` and `FindRuns[Command]` | The runs, by the bus and so by any [gateway](../entrypoints/README.md) |
| `PipelineRuns.of()` | The same from code: `read`, `find`, `forget` |
| `PipelineRuns.of().abandoned(pipeline)` | The runs whose worker stopped renewing its lease |

## What it does not do

- **It undoes nothing.** A step that failed leaves what the others did. What has to be taken back is one more use
  case, which you write, and `always` is a place to call it.
- **It does not make a step safe to repeat.** A process that stopped in the middle of a charge leaves the step as
  running, and going on runs it again. The step gives the bank the same [key](reliability/idempotency.md).
- **It runs no steps at the same time.** They go one after another.
- **It does not start by itself.** A [cron](../entrypoints/cron.md), a queue or a person calls it.
- **The steps are not one transaction.** Each Feature commits what it did. What has to be one is a Feature, or a
  service that opens a [unit of work](../core/persistence/transactions.md).
- **It does not store what a step answered.** Only its state, and the message of what failed.

[Implementation](../../sincpro_framework/plugins/pipelines/) · [Tests](../../tests/plugins/pipelines/) ·
[Application components](README.md)
