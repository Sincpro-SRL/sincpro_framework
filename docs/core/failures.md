# Failures and error handlers

A use case may fail because of invalid data, an access decision, a violated invariant, contention or an unavailable dependency. Classify errors in the layer that understands the failure. The same classification feeds gateways, retry policy and operations. A message intended for a caller and diagnostic details intended for logs have different audiences.

Register handlers at Feature, ApplicationService or framework scope. A handler may supply a response or leave the failure to the outer boundary. Verify both the handled response and the propagated error. Retry a write only when the effect has a recovery or idempotency contract.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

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
