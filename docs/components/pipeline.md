# `Pipeline`

## 1. What it is for

A plan the server walks: steps in order, each a Feature, the run stored so it resumes where it
failed. Use it for a nightly close, an onboarding with external calls. Not for a state clients
build (`Interaction`), nor for one atomic write (a `Feature`).

## 2. What the project writes

```python
@billing.app_service(CommandRunNightly)
@rest.post("/nightly")
class RunNightly(Pipeline, ApplicationService):
    steps = [CommandCloseDay, CommandIssueInvoices, CommandNotifyAccounting]
    always = CommandReleaseLocks                # runs whatever happened
```

## 3. What it gets

One operation, its DTO; the run as data (`PipelineRuns.of()`), read with `GetRun` — a `ReadOnly`,
so a `GET`.

## 4. Its REST resource

One DTO: a route of its own (`@rest.post("/nightly")`); its run read at a route the project
gives `GetRun`.

## 5. Its events and notices

Each step is a use case: it announces its start and its outcome as any other
(`ExecutionStarted`, `ExecutionCompleted`, `ExecutionFailed`).

## 6. What to override

`command_of(step, dto)` — how a step is filled from the call; `answer(dto, failure)` — what the
call answers. Declared, not written: `steps`, `always`, `by`, `resume`, `lease`, `retry`.

## 7. The trace of one request

```text
POST /billing/nightly -> the run stored -> each step through feature_bus, the run moved
  a step fails -> the run says where; a call with the same run id resumes from there
<- the run as it stands
```

## 8. What `find_problems` checks

Nothing of its own: `gateway.verify()` refuses a surface that does not hold.
Depth: [core/pipelines.md](../core/pipelines.md).
