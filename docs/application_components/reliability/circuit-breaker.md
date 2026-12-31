# Circuit breakers

A `CircuitBreaker` stops calling a system that is failing and tries it again a little later. While it is
open, a call fails at once, with the time to come back, and does not wait for an answer that will not
come. It goes around the adapter that makes the call.

## The problem: somebody else's outage becomes yours

The payment provider stops answering. Each charge waits thirty seconds for it, and forty charges a second
arrive. In a minute every thread of the service is waiting for the provider, and the page that lists the
products, which needs nothing from it, does not answer either. The provider comes back, finds all the
retries at its door and falls again.

## The engineering concept

- The **circuit breaker** (Nygard, *Release It!*;
  [Fowler](https://martinfowler.com/bliki/CircuitBreaker.html)) has three states. *Closed*, calls go
  through. *Open*, they fail at once. *Half open*, one is let through to try, and its result closes the
  circuit or opens it again.
- What opens it is the health of the other system, not its answers: an invoice it refuses is a system that
  works.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| A short timeout | Each call gives up sooner | Always needed. Every call still pays it |
| [Resilience4j](https://resilience4j.readme.io/docs/circuitbreaker), [Polly](https://www.pollydocs.org/strategies/circuit-breaker.html) | A breaker per process, by the rate of failures | Fine control. Each replica finds out on its own |
| [Istio](https://istio.io/latest/docs/tasks/traffic-management/circuit-breaking/), Envoy | The network takes an unhealthy host out | No code. Knows statuses and connections, and nothing of what an answer means |

## How Sincpro does it, and why

- **Failures in a row, five by default.** A number anybody can check in a log. An answer between two
  failures starts the count again.
- **The classification of the framework says what a failure is.** Not answering, an outcome nobody knows,
  a quota that ran out and an error nobody declared count. *Invalid*, *not found* and a rule of the
  business are answers. `counts=` says it another way.
- **The replicas open together.** Its state lives where the context is stored, so what one replica
  learned the others know. Built once with the adapter, it reads the store at each call and follows the
  bus that is running.
- **One call tries.** When its time passes, the first one through is the probe and the others are told to
  come back in a second. The provider does not meet the whole queue.
- **A store that does not answer blocks nobody.** The calls go through unguarded for half a minute: the
  circuit protects from the provider, not from its own memory.

```mermaid
stateDiagram-v2
    [*] --> Closed
    Closed --> Closed: an answer clears the count
    Closed --> Open: five failures in a row
    Open --> HalfOpen: 30 seconds pass
    HalfOpen --> Closed: the probe is answered
    HalfOpen --> Open: the probe fails
```

## Executable example

### Open, wait, try again

```python
from datetime import UTC, datetime, timedelta

from sincpro_framework import exceptions
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.infrastructure.circuit_breaker import CircuitBreaker, CircuitOpen, CircuitState

at = [datetime(2026, 10, 24, tzinfo=UTC)]               # one clock, moved by hand
store = InMemoryKeyValue(now=lambda: at[0])


class ProviderDown(exceptions.ServiceUnavailableError):
    pass


def send() -> str:
    raise ProviderDown("the provider did not answer")


provider = CircuitBreaker(
    "provider",
    failures=3,                                         # in a row
    open_for=timedelta(seconds=30),
    store=store,                                        # the context's when not given
    clock=lambda: at[0].timestamp(),
)

for _ in range(3):
    try:
        provider.call(send)
    except ProviderDown:
        pass

try:
    provider.call(send)                                 # not made: it fails at once
except CircuitOpen as refused:
    assert refused.retry_after == timedelta(seconds=30)
assert provider.state() is CircuitState.OPEN

at[0] += timedelta(seconds=31)                          # its time passed
assert provider.state() is CircuitState.HALF_OPEN
assert provider.call(lambda: "back") == "back"          # the one call let through was answered
assert provider.state() is CircuitState.CLOSED
```

### Around an adapter, or around anything

```python
import asyncio

bank = CircuitBreaker("bank-docs", store=InMemoryKeyValue())


class BankClient:                                       # the usual way: the adapter is given it
    def __init__(self, circuit_breaker: CircuitBreaker) -> None:
        self.circuit_breaker = circuit_breaker

    def transfer(self, number: str) -> str:
        with self.circuit_breaker:
            return number                               # the call to the bank goes here


@bank                                                   # a function
def transfer(number: str) -> str:
    return number


@bank                                                   # a coroutine
async def transfer_later(number: str) -> str:
    return number


@bank                                                   # a generator: guarded while iterated
def pages():
    yield "page 1"
    yield "page 2"


assert BankClient(bank).transfer("T-1") == "T-1"
assert transfer("T-2") == "T-2"
assert asyncio.run(transfer_later("T-3")) == "T-3"
assert bank.call(transfer, "T-4") == "T-4"
assert list(pages()) == ["page 1", "page 2"]
```

### Its state is the context's

```python
from sincpro_framework import DataTransferObject, Feature, BoundedContext
from sincpro_framework.context.adapters.stores import InMemoryContexts

payments = CircuitBreaker("payments-docs", failures=1)  # no store: the context's
contexts = InMemoryContexts()                           # KeyValueContexts(RedisKeyValue(...)) on replicas
shop = BoundedContext("circuits-shop", log_after_execution=False)
shop.store_context_in(contexts)


class CommandCharge(DataTransferObject):
    amount: int


@shop.feature(CommandCharge)
class Charge(Feature):
    def execute(self, dto: CommandCharge) -> None:
        payments.call(send)


for refused_with in (ProviderDown, CircuitOpen):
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

### The deadline goes inside

A coroutine cancelled from outside did not fail: whoever asked stopped waiting, and nothing is counted.
Put the deadline inside the circuit, where a provider that hangs is a failure.

```python
hung_provider = CircuitBreaker("hung-docs", failures=2, store=InMemoryKeyValue())


@hung_provider
async def wait_on_the_provider() -> None:
    await asyncio.sleep(0.05)                           # stands for the provider hanging


@hung_provider
async def wait_with_a_deadline() -> None:
    async with asyncio.timeout(0.01):                   # the deadline inside: a failure
        await asyncio.sleep(0.05)


for _ in range(2):
    try:
        asyncio.run(asyncio.wait_for(wait_on_the_provider(), 0.01))   # cancelled from outside
    except TimeoutError:
        pass
assert hung_provider.state() is CircuitState.CLOSED                   # never counted

for _ in range(2):
    try:
        asyncio.run(wait_with_a_deadline())
    except TimeoutError:
        pass
assert hung_provider.state() is CircuitState.OPEN
```

### In front of a bounded context on another host

A [remote context](../../entrypoints/remote-contexts.md) has one when it is asked for: with
`hosted_by(…, circuit_breaker=billing_circuit)`, or in the address of the configuration.

```python
billing_circuit = CircuitBreaker(
    "billing", failures=3, counts=lambda error: getattr(error, "unreached", False)
)
```

```python
from sincpro_framework.remote_execution import HostedAt

assert HostedAt.parse("grpc://billing-svc:50051").circuit_breaker is False
guarded = HostedAt.parse("grpc://billing-svc:50051?circuit_breaker=on")
assert (guarded.circuit_breaker, guarded.circuit_breaker_failures, guarded.circuit_breaker_open_for) == (True, 5, 30.0)
tuned = HostedAt.parse(
    "grpc://billing-svc:50051?circuit_breaker=on&circuit_breaker_failures=3&circuit_breaker_open_for=10"
)
assert (tuned.circuit_breaker_failures, tuned.circuit_breaker_open_for) == (3, 10.0)
```

## Reference

### `CircuitBreaker(name, …)` (`sincpro_framework.infrastructure.circuit_breaker`)

| Option | Default | Effect |
|---|---|---|
| `name` | | The system it guards. The same name is the same circuit for whoever shares the store |
| `failures` | 5 | Failures in a row that open it |
| `open_for` | 30 seconds | How long it stays open before one call tries |
| `probe_for` | `open_for` | How long that call keeps the others out. Give more than the longest call takes |
| `counts` | the classification | `counts(error)`: whether an error is a failure of the system |
| `store` | the context's | A `KeyValueStore`, for a script or a test |
| `clock` | `time.time` | A test's own |

| Used as | |
|---|---|
| `with circuit:`, `async with circuit:` | A block |
| `@circuit` | A function, a method, a coroutine or a generator |
| `circuit.call(function, …)` | One call |
| `circuit.state()` | `CLOSED`, `OPEN` or `HALF_OPEN`, for a page of health |

### What counts by default

| Kind of the error | Counts |
|---|---|
| `unavailable`, `unknown_outcome`, `exhausted`, `internal` | Yes: it did not answer, or failed in a way nobody declared |
| Any other: `invalid`, `not_found`, `conflict`, `domain`… | No: it answered |
| A call that never ended: cancelled, interrupted, a generator left halfway | Neither. Nothing is counted, nothing is cleared |

### What a refused caller gets

`CircuitOpen` has the kind `unavailable` and its `retry_after`, a second at least: 503 with `Retry-After`
over HTTP, and a [pipeline](../pipelines.md) and a [queue](../../entrypoints/queue.md) run the step again
after it.

## What it does not do

- **It gives no answer in place of the other system.** What to show meanwhile, the last price known or a
  charge left pending, is the use case's to decide when it catches `CircuitOpen`.
- **It shortens no call.** Until it opens, each one lasts what its timeout says: set one in the client.
- **It measures no rate.** It counts failures in a row, so a system that fails one call in three never
  opens it. The [metrics](../metrics.md) tell that one.
- **It retries nothing.** Repeating a call is the [HTTP client's](http-client.md) work, which takes a
  circuit and does not repeat against an open one.

[Implementation](../../../sincpro_framework/infrastructure/circuit_breaker/circuit_breaker.py) ·
[Tests](../../../tests/infrastructure/circuit_breaker/test_circuit_breaker.py) ·
[Rate limiting](rate-limits.md) · [HTTP client](http-client.md) ·
[Remote contexts](../../entrypoints/remote-contexts.md)
