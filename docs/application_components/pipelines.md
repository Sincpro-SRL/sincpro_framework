# Pipelines

A pipeline is an ApplicationService with named steps and run state. Use it when a server owns step ordering, retries and waiting conditions. Register the Features the steps invoke and choose the run storage needed to resume.

## What must survive a restart?

A nightly settlement can collect invoices, wait for approval and then post results. A call
stack disappears when the process stops. A run identifier and recorded steps give the next
process a place to resume. If an external transfer succeeded before its step was recorded, the
resumed step must recover the transfer outcome before attempting another.

For each step define what it commits, what it can safely repeat and how it knows whether a previous attempt completed. A run record coordinates the pipeline, while each external side effect still depends on its own provider contract.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### A recipe

```python
from sincpro_framework import ApplicationService, DataTransferObject, Feature, UseFramework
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


billing = UseFramework("billing-pipelines", log_after_execution=False)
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
retrying = UseFramework("billing-retry", log_after_execution=False)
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


approvals = UseFramework("billing-approvals", log_after_execution=False)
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
