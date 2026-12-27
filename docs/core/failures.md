# Failures and error handlers

A use case may fail because of invalid data, an access decision, a violated invariant, contention or an unavailable dependency. Classify errors in the layer that understands the failure. The same classification feeds gateways, retry policy and operations. A message intended for a caller and diagnostic details intended for logs have different audiences.

Register handlers at Feature, ApplicationService or framework scope. A handler may supply a response or leave the failure to the outer boundary. Verify both the handled response and the propagated error. Retry a write only when the effect has a recovery or idempotency contract.

<a id="failure-classification"></a>

## Translate failures at the right boundary

An exception can declare a `failure_kind`. The framework also classifies DTO validation
errors as invalid input and unexpected exceptions as internal failures. Choose a failure
kind based on what the caller can do with the outcome.

| Failure | What the caller can do |
|---|---|
| Invalid input or an unmet domain rule | Correct the input or meet the business precondition before retrying. |
| Authentication or permission refusal | Establish a valid identity or resolve the permission policy. |
| Conflict with current state | Read the current state and decide whether to reconcile or abandon the edit. |
| Idempotency key reused with a different payload | Investigate the intent represented by the key. A key already used for one operation cannot safely identify a different one. |
| Work in progress, resource exhaustion or unavailability | Respect the retry policy and any retry timing the boundary supplies. |
| Unknown write outcome | Recover the outcome using an idempotency record or an authorized lookup before repeating the effect. |
| Unexpected failure | Include the operation and correlation identity in diagnostics. Return a sanitized problem to the caller. |

A Feature error handler can turn a failure into a normal response before the outer application
scope sees it. Use this where a response is part of that operation's contract. If the exception
must travel to the boundary, leave it unhandled at that scope. Then the entrypoint maps its
classification to the protocol. HTTP, RPC and queue settlement have different representations.

[Classification implementation](../../sincpro_framework/common/failures/classification.py) ·
[Cross-wire tests](../../tests/entrypoints/test_failures_across_wires.py) ·
[Queue settlement](../entrypoints/queue.md#settlement) ·
[Diagnose HTTP requests](../entrypoints/fastapi.md#diagnose-http)

<a id="one-problem"></a>

## One problem on every wire

`problem_of(error)` turns any exception into a `Problem`: the kind, a stable `reason`, what the
caller may read, the next step and the trace it failed in. Each entrypoint draws that same object
in its own encoding, so a client learns one vocabulary.

| Wire | Where the problem travels |
|---|---|
| FastAPI | The body, as `application/problem+json` (RFC 9457) |
| REST | `error` in the body, with the status of its kind |
| JSON-RPC | `error.data` |
| gRPC | `google.rpc.Status`: `ErrorInfo.metadata`, `RetryInfo`, `BadRequest` |
| MCP | A tool error: its text, and the problem as structured content |

A client switches on `next_step` and `reason`, never on the text. A person reports `trace_id`: it
is the one the failure's log line, span and GlitchTip event carry, so what they read leads to what
happened. It is absent when nothing traces or no bus ran.

An error changes its own problem by what it declares: `failure_kind`, `next_step`, `guidance`,
`retry_after`, or `refine_problem(problem)` for anything else. Only the message of an error written
for the caller is told; an unexpected exception says `INTERNAL` and its trace.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### A failure as every wire tells it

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

### Answering, or passing it on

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

### A chain: who runs first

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
```

### Replacing one, switching one off

```python
def answer_v2(error: Exception):
    return ResponsePay(paid=0, error="declined, try another card")


payments.add_feature_error_handler(answer_v2, replaces=answer)    # in its place and its order
payments.without_error_handler(log)                               # off, in any of the three chains

assert payments(CommandPay(amount=500), ResponsePay).error == "declined, try another card"
```

### Registered after the bus was built

```python
payments = new_payments()
try:
    payments(CommandPay(amount=500))           # built here, with no handler
except CardDeclined:
    pass

payments.add_global_error_handler(lambda error: ResponsePay(paid=0, error="handled late"))

assert payments(CommandPay(amount=500), ResponsePay).error == "handled late"
```
