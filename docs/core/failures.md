# Failures and error handlers

An error says who has to do something about it: the caller, the developer, or nobody but the clock. From
that one word every wire takes its status, the client knows whether to try again, a queue decides what
happens to the message, and whoever is on call is woken up or not. A use case raises the error; nobody
else has to interpret it.

## The problem: a 500 for everything

An invoice that does not exist answers 500 in one route and 200 with `{"error": "…"}` in another. The
application cannot tell a card that was declined from a database that is down, so it offers to try again
in both cases. The queue gives a message with a wrong date back to the broker forever. The error tracker
has four thousand reports a day, of which eleven are bugs. And one of the answers has shown a customer the
address of the database with its password.

## The engineering concept

- A failure is part of the contract of an operation. [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457)
  gives it a shape over HTTP, and Google's [AIP-193](https://google.aip.dev/193) one that also serves
  gRPC.
- The person who can fix it decides its class: what the caller sent, a rule of the business, the code, or
  another system. What each one needs to read is different.
- A **chain of responsibility**: each handler answers the error or passes it on.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| A `try` in each route | The status is written beside the call | Every route decides again, and one of them forgets |
| Handlers by type of the web framework ([Spring](https://docs.spring.io/spring-framework/reference/web/webmvc/mvc-ann-rest-exceptions.html), FastAPI) | One place maps each class to a status | Good over HTTP. The queue and the RPC need a table of their own |
| The status inside the domain (`Http404` in Django) | The rule raises what the web understands | Short. The domain knows about HTTP |
| Results instead of exceptions (`Result`, `Either`) | The signature says how it can fail | Explicit, and every caller has to unpack it |

## How Sincpro does it, and why

- **One word, `failure_kind`, on the class of the error.** Its base already has one. The domain says
  `NOT_FOUND` and not 404: each wire has a table from the kinds to its codes, and nobody else has one.
- **Every wire tells the same problem.** The kind, a stable `reason`, what the caller may read, what to do
  next and the trace it failed in. A client learns one vocabulary.
- **Only what was written for the caller is told to it.** The message of a `ClientError` or a
  `DomainError` is. Of anything else, only the kind and the trace: the rest is in the log.
- **An answer is not a fault.** A card that was declined writes a line in the log and goes on. A crash is
  reported once, by the bus where it happened, with its traceback.
- **A handler answers, or it raises.** What it returns is the answer of the use case. That is why one that
  only wants to look has to raise again.

```mermaid
flowchart TD
    Raise["execute raises"] --> Judge{"Written for<br/>who called?"}
    Judge -- "ClientError, DomainError" --> Line["A line in the log"]
    Judge -- "anything else" --> Report["Reported once,<br/>with its traceback"]
    Line --> Handlers
    Report --> Handlers["The error handlers, in order:<br/>of the layer, then of the bus"]
    Handlers -- one returns --> Answer["That is the answer"]
    Handlers -- all of them raise --> Problem["problem_of(error)"]
    Problem --> Rest["REST: 404, problem+json"]
    Problem --> Rpc["JSON-RPC: -32004, data"]
    Problem --> Grpc["gRPC: NOT_FOUND, details"]
    Problem --> Queue["Queue: dead letter, or again later"]
```

## Executable example

### An error of the project, as every wire tells it

```python
from sincpro_framework import NextStep, problem_of
from sincpro_framework.exceptions import ClientError, FailureKind


class InvoiceNotFound(ClientError):
    failure_kind = FailureKind.NOT_FOUND
    next_step = NextStep.FIX_REQUEST
    guidance = "Check the number on the printed copy."


told = problem_of(InvoiceNotFound("invoice F-9 does not exist"))
assert (told.status, told.reason, told.next_step) == (404, "INVOICE_NOT_FOUND", "fix_request")
assert told.guidance == "Check the number on the printed copy."

crash = problem_of(RuntimeError("postgres://admin:password@database"))
assert (crash.status, crash.reason, crash.detail) == (500, "INTERNAL", None)
```

### What it discloses besides

```python
from sincpro_framework import Problem
from sincpro_framework.ddd import DomainError


class OverCreditLimit(DomainError):
    def __init__(self, limit: int) -> None:
        super().__init__(f"the credit limit of this customer is {limit}")
        self.limit = limit

    def refine_problem(self, problem: Problem) -> Problem:
        return problem.model_copy(update={"extensions": {"limit": self.limit}})


body = problem_of(OverCreditLimit(500)).body()
assert (body["kind"], body["limit"]) == ("domain", 500)
```

### Answer it, or pass it on

```python
from sincpro_framework import DataTransferObject, Feature, UseFramework


class CommandPay(DataTransferObject):
    amount: int


class ResponsePay(DataTransferObject):
    paid: int
    error: str = ""


class CardDeclined(Exception):
    pass


def new_payments() -> UseFramework:
    payments = UseFramework("payments-errors", log_after_execution=False)

    @payments.feature(CommandPay)
    class Pay(Feature):
        def execute(self, dto: CommandPay) -> ResponsePay:
            if dto.amount > 100:
                raise CardDeclined("over the card's limit")
            return ResponsePay(paid=dto.amount)

    return payments


payments = new_payments()
payments.add_feature_error_handler(lambda error: ResponsePay(paid=0, error=str(error)))

assert payments(CommandPay(amount=500), ResponsePay) == ResponsePay(
    paid=0, error="over the card's limit"
)
```

One that only looks has to raise again. Without that line, its `None` would be the answer.

```python
seen: list[str] = []


def watch(error: Exception):
    seen.append(type(error).__name__)
    raise error                       # seen, and still an error


payments = new_payments()
payments.add_feature_error_handler(watch)

try:
    payments(CommandPay(amount=500))
    raise AssertionError("the error should have reached the caller")
except CardDeclined:
    pass
assert seen == ["CardDeclined"]
```

### Several of them: who goes first, and another in its place

```python
order: list[str] = []


def log(error: Exception):
    order.append("log")
    raise error


def answer(error: Exception):
    order.append("answer")
    return ResponsePay(paid=0, error="declined")


payments = new_payments()
payments.add_feature_error_handler(answer, sequence=90)      # registered first, runs last
payments.add_feature_error_handler(log)

assert payments(CommandPay(amount=500), ResponsePay).error == "declined"
assert order == ["log", "answer"]


def answer_with_advice(error: Exception):
    return ResponsePay(paid=0, error="declined, try another card")


payments.add_feature_error_handler(answer_with_advice, replaces=answer)   # its place and its order
payments.without_error_handler(log)                                       # off, wherever it was

assert payments(CommandPay(amount=500), ResponsePay).error == "declined, try another card"
```

## Reference

<a id="failure-classification"></a>

### Which base

| The one who has to act | Raise a subclass of | Kind it starts with | What the caller reads |
|---|---|---|---|
| Whoever called: what it sent is wrong | `ClientError` (`sincpro_framework.exceptions`) | `invalid` | Its message |
| Nobody: a rule of the business says no | `DomainError` (`sincpro_framework.ddd`) | `domain` | Its message |
| The developer | `ProgrammingError` | `internal` | Nothing of it |
| Time: something did not answer | `ServiceUnavailableError` | `unavailable` | Nothing of it |
| Somebody, asking first: it was sent and nobody answered | `OutcomeUnknownError` | `unknown_outcome` | Nothing of it |

All of them are `FrameworkError`. Anything else is a crash nobody foresaw: `internal`. A DTO that does not
validate is `invalid`, with each of its fields.

### What each kind becomes

| `FailureKind` | HTTP | JSON-RPC | gRPC | `next_step` | A queue |
|---|---|---|---|---|---|
| `INVALID` | 422 | -32602 | `INVALID_ARGUMENT` | `fix_request` | dead letter |
| `UNAUTHENTICATED` | 401 | -32001 | `UNAUTHENTICATED` | `authenticate` | dead letter |
| `PERMISSION_DENIED` | 403 | -32003 | `PERMISSION_DENIED` | `ask_for_access` | dead letter |
| `NOT_FOUND` | 404 | -32004 | `NOT_FOUND` | `do_not_retry` | dead letter |
| `DOMAIN` | 422 | -32010 | `FAILED_PRECONDITION` | `do_not_retry` | dead letter |
| `KEY_REUSED` | 422 | -32022 | `FAILED_PRECONDITION` | `fix_request` | dead letter |
| `CONFLICT` | 409 | -32009 | `ABORTED` | `refresh_and_retry` | again |
| `IN_PROGRESS` | 409 | -32029 | `ABORTED` | `retry_later` | again |
| `EXHAUSTED` | 429 | -32029 | `RESOURCE_EXHAUSTED` | `retry_later` | again |
| `UNAVAILABLE` | 503 | -32000 | `UNAVAILABLE` | `retry_later` | again |
| `UNKNOWN_OUTCOME` | 504 | -32024 | `DEADLINE_EXCEEDED` | `verify_then_retry` | again |
| `INTERNAL` | 500 | -32603 | `INTERNAL` | `retry_later` | again |

### What an error may say of itself

| On the class, or on the instance | Changes |
|---|---|
| `failure_kind` | Its kind, and everything the table above gives it |
| `next_step`, `guidance` | What the caller does next, as a `NextStep` and in words |
| `retry_after` | How long to wait: seconds, or a `timedelta` |
| `refine_problem(self, problem)` | Anything else of what is told: a limit, a permission that is missing |

<a id="one-problem"></a>

### The `Problem`

`problem_of(error)` builds it, and each wire writes it in its own way.

| Member | |
|---|---|
| `kind`, `reason`, `status` | The kind; the name of the error in capitals, `INVOICE_NOT_FOUND`; the status of HTTP. A client switches on the first two |
| `title`, `detail`, `guidance` | For people, the first and the last in the language of the call |
| `next_step`, `retryable`, `retry_after` | What to do, and when |
| `errors` | Each field that was wrong: `pointer`, `detail`, and the `rule` that refused it |
| `trace_id` | What a person reads to whoever looks into it. Its log line, its span and its report carry the same one |
| `extensions` | What the error disclosed. It travels beside the others, with no nesting |

| Wire | Where it travels |
|---|---|
| FastAPI | The body, `application/problem+json`: [diagnose a request](../entrypoints/fastapi.md#diagnose-http) |
| REST over Starlette | `error` in the body |
| JSON-RPC | `error.data` |
| gRPC | `google.rpc.Status`, with `ErrorInfo`, `RetryInfo` and `BadRequest` |
| MCP | The error of the tool: its text, and the problem as structured content |

### The handlers

| Method of the bus | Hears |
|---|---|
| `add_feature_error_handler(handler)` | What a Feature raises, before the ApplicationService that called it |
| `add_app_service_error_handler(handler)` | What an ApplicationService raises |
| `add_global_error_handler(handler)` | What was left, on its way out |
| `without_error_handler(handler)` | Switches one off, of the three |
| `ignore_sentry_exceptions(…)`, `report_sentry_exceptions(…)` | Which errors are reported, against what their base says |

They run in the order they were registered. `sequence=`, `before=`, `after=` and `replaces=` say another
one, as in every [extension point](composition.md). One registered after the first call answers from the
next.

## What it does not do

- **It retries nothing.** It says whether trying again helps, and when. The client, the queue or the
  [pipeline](../application_components/pipelines.md) decides.
- **It hides no error.** One that a handler answered was reported already, if it was a fault.
- **It translates no library.** An error of a database or of a provider is a crash until the adapter that
  knows it raises one of yours.
- **It does not undo what was done** before the failure: that is the
  [transaction](persistence/transactions.md), for what is in one.

[Classification](../../sincpro_framework/common/failures/classification.py) ·
[Problem](../../sincpro_framework/problem.py) ·
[One failure on every wire](../../tests/entrypoints/test_failures_across_wires.py) ·
[Queue settlement](../entrypoints/queue.md#settlement) · [Execution](execution.md)
