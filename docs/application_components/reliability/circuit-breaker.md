# Circuit breakers

A circuit breaker stops repeatedly calling a dependency during qualifying failures and permits a recovery probe according to its policy. Put it near the adapter so it classifies dependency availability, not whether a business decision succeeded.

## Which failures should open a circuit?

Repeated timeouts can consume worker capacity on calls unlikely to succeed. Temporarily refusing those calls gives the dependency time to recover. A valid refusal such as an invoice exceeding its limit says nothing about dependency health. Classifying it as an outage would penalize unrelated callers.

Configure failure classification and timeout policy for that dependency. Decide whether replicas should coordinate the circuit and what the caller sees when it opens.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### Opening, waiting, trying again

```python
from datetime import UTC, datetime, timedelta

from sincpro_framework import exceptions
from sincpro_framework.infrastructure.circuit_breaker import CircuitBreaker, CircuitOpen, CircuitState
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue

at = [datetime(2026, 10, 24, tzinfo=UTC)]               # one clock, moved by hand
store = InMemoryKeyValue(now=lambda: at[0])


class GatewayDown(exceptions.ServiceUnavailableError):
    pass


def send() -> str:
    raise GatewayDown("the gateway did not answer")


gateway = CircuitBreaker(
    "gateway",
    failures=3,                                         # in a row
    open_for=timedelta(seconds=30),
    store=store,                                        # the context's when not given
    clock=lambda: at[0].timestamp(),
)

for _ in range(3):
    try:
        gateway.call(send)
    except GatewayDown:
        pass

try:
    gateway.call(send)                                  # not made: it fails at once
except CircuitOpen as refused:
    assert refused.retry_after == timedelta(seconds=30)
assert gateway.state() is CircuitState.OPEN

at[0] += timedelta(seconds=31)                          # its time passed
assert gateway.state() is CircuitState.HALF_OPEN
assert gateway.call(lambda: "back") == "back"           # the one call let through answered
assert gateway.state() is CircuitState.CLOSED
```

### Any way to call: a block, a function, a method, a coroutine, a generator — or the adapter's own

```python
import asyncio

siat = CircuitBreaker("siat-docs", store=InMemoryKeyValue())


with siat:                                              # a block
    issued = "F-1"


@siat                                                   # a function
def issue(number: str) -> str:
    return number


@siat                                                   # a coroutine
async def issue_later(number: str) -> str:
    return number


class SiatClient:                                       # the usual way: the adapter takes it
    def __init__(self, circuit_breaker: CircuitBreaker) -> None:
        self.circuit_breaker = circuit_breaker

    def issue(self, number: str) -> str:
        with self.circuit_breaker:
            return number                               # the SOAP call goes here


@siat                                                   # a generator: guarded while iterated
def pages():
    yield "page 1"
    yield "page 2"


assert issue("F-2") == "F-2"
assert asyncio.run(issue_later("F-3")) == "F-3"
assert SiatClient(siat).issue("F-4") == "F-4"
assert siat.call(issue, "F-5") == "F-5"
assert list(pages()) == ["page 1", "page 2"]
```

### Where its state lives: the context's

```python
from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.context.adapters.stores import InMemoryContexts

payments = CircuitBreaker("payments-docs", failures=1)         # no store: the context's
contexts = InMemoryContexts()                           # KeyValueContexts(RedisKeyValue(...)) on replicas
shop = UseFramework("circuits-shop", log_after_execution=False)
shop.store_context_in(contexts)


class CommandCharge(DataTransferObject):
    amount: int


@shop.feature(CommandCharge)
class Charge(Feature):
    def execute(self, dto: CommandCharge) -> None:
        payments.call(send)


for refused_with in (GatewayDown, CircuitOpen):
    try:
        shop(CommandCharge(amount=10))
    except refused_with:
        pass

assert contexts.leases().store.get("sincpro:circuit_breaker:payments-docs:open") is not None
```

### What counts as a failure

```python
from sincpro_framework.ddd.exceptions import DomainError


class InvoiceRefused(DomainError):
    pass


def refuse() -> str:
    raise InvoiceRefused("the invoice does not balance")


strict = CircuitBreaker("strict-docs", failures=1, store=InMemoryKeyValue())
for _ in range(3):
    try:
        strict.call(refuse)
    except InvoiceRefused:
        pass
assert strict.state() is CircuitState.CLOSED            # answers, never failures

picky = CircuitBreaker(
    "picky-docs",
    failures=1,
    store=InMemoryKeyValue(),
    counts=lambda error: isinstance(error, InvoiceRefused),   # the project says otherwise
)
try:
    picky.call(refuse)
except InvoiceRefused:
    pass
assert picky.state() is CircuitState.OPEN
```

```python
hung_gateway = CircuitBreaker("hung-docs", failures=2, store=InMemoryKeyValue())


@hung_gateway
async def wait_on_the_gateway() -> None:
    await asyncio.sleep(0.05)                           # stands for the gateway hanging


@hung_gateway
async def wait_with_its_deadline() -> None:
    async with asyncio.timeout(0.01):                   # the deadline inside: a failure
        await asyncio.sleep(0.05)


for _ in range(2):
    try:
        asyncio.run(asyncio.wait_for(wait_on_the_gateway(), 0.01))   # cancelled from outside
    except TimeoutError:
        pass
assert hung_gateway.state() is CircuitState.CLOSED                   # never counted

for _ in range(2):
    try:
        asyncio.run(wait_with_its_deadline())
    except TimeoutError:
        pass
assert hung_gateway.state() is CircuitState.OPEN
```

### A bus hosted by another service: one when asked for

```python
billing_circuit = CircuitBreaker(
    "billing", failures=3, counts=lambda error: getattr(error, "unreached", False)
)
```

```python
from sincpro_framework.remote_execution import HostedAt

assert HostedAt.parse("grpc://billing-svc:50051").circuit_breaker is False          # as always
guarded = HostedAt.parse("grpc://billing-svc:50051?circuit_breaker=on")
assert (guarded.circuit_breaker, guarded.circuit_breaker_failures, guarded.circuit_breaker_open_for) == (True, 5, 30.0)
tuned = HostedAt.parse(
    "grpc://billing-svc:50051?circuit_breaker=on&circuit_breaker_failures=3&circuit_breaker_open_for=10"
)
assert (tuned.circuit_breaker_failures, tuned.circuit_breaker_open_for) == (3, 10.0)
```
