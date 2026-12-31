# Rate limiting

A `RateLimiter` lets so many calls through in a while: a hundred purchases a second, five attempts a
minute for each user, ten calls a second to a bank that allows ten. The ones past it are refused with
the time to come back, or made to wait their turn. The count is shared by every replica.

## The problem: one buyer, or one quota

Tickets go on sale at ten. A script asks for seats two hundred times a second, and everybody else gets an
error. The other direction is quieter. The bank allows ten calls a second to the whole company, the
invoicing of the night sends them as fast as it can, and at the eleventh the bank refuses the rest and
blocks the account for an hour. A counter in each replica solves neither: with four replicas, four times
the limit.

## The engineering concept

- The **token bucket**: a bucket fills at a fixed rate, each call takes one, and an empty bucket refuses.
  It admits a burst and then a pace. Stripe describes it in
  [Scaling your API with rate limiters](https://stripe.com/blog/rate-limiters).
- **GCRA**, the generic cell rate algorithm of [redis-cell](https://github.com/brandur/redis-cell), is the
  same bucket kept as one number: the moment the next call is due.
- A caller is told so with the status
  [429](https://www.rfc-editor.org/rfc/rfc6585) and `Retry-After`. One's own calls to somebody else are
  paced, which Azure calls the
  [rate limiting pattern](https://learn.microsoft.com/en-us/azure/architecture/patterns/rate-limiting-pattern).

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| The edge: Kong, NGINX, a cloud's firewall | Counts by address or by key, before the service | The right place for a ceiling of the whole service. Knows no user, no tenant and no use case |
| A counter per window in Redis | `INCR` on a key per minute | Easy. Twice the limit fits across the edge of two windows |
| A library in the process (slowapi, Bucket4j) | A decorator on the route | Close to the code. On the route, so a queue or a script goes around it |
| A queue with few workers | The pace is the number of workers | For what may wait. Nobody is answered at once |

## How Sincpro does it, and why

- **Refused or waited for.** Without `wait`, a call past the limit is refused at once: what a buyer or a
  script should get. With `wait`, it takes its turn and waits for it: what a bank with a quota needs.
  Callers go in the order they asked.
- **Around any code.** A block, a function, a coroutine or an interceptor on the bus, which limits the use
  case whichever way it was called.
- **Each one with a count of its own.** `by="user_id"` or `by="tenant_id"` reads the context of the call.
- **Exact, in one value.** The edge between two windows lets nobody in twice, a refused call writes
  nothing, and two replicas that write at once are told apart.
- **Watched before it refuses.** `enforce=False` counts the calls it would refuse and lets them through:
  a limit is tried on real traffic first.
- **A store that does not answer refuses nobody.** Calls go through uncounted for half a minute. A limit
  that cannot be counted is no reason to turn the business away.

```mermaid
flowchart LR
    Call["A call"] --> Turn{"Its turn is now?"}
    Turn -- yes --> Runs["It runs"]
    Turn -- "in 0.1 s" --> May{"May it wait<br/>that long?"}
    May -- yes --> Waits["It waits, then runs"]
    May -- no --> Watching{"enforce?"}
    Watching -- "False" --> Counted["Counted, and it runs"]
    Watching -- "True" --> Refused["RateLimited, retry_after<br/>429 over HTTP"]
```

## Executable example

### Refused at once: in front of a use case

```python
from datetime import UTC, datetime, timedelta

from sincpro_framework import CallNext, DataTransferObject, Feature, BoundedContext
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.infrastructure.rate_limiter import RateLimited, RateLimiter

at = [datetime(2026, 11, 19, 12, 0, tzinfo=UTC)]        # one clock, moved by hand
store = InMemoryKeyValue(now=lambda: at[0])

per_buyer = RateLimiter(
    "purchases",
    2,                                                  # calls
    per=timedelta(minutes=1),                           # every minute
    by="user_id",                                       # a count for each user
    store=store,                                        # the context's when not given
    clock=lambda: at[0].timestamp(),
)

shop = BoundedContext("rate-limited-shop", log_after_execution=False)


class CommandBuy(DataTransferObject):
    seat: int


@shop.feature(CommandBuy)
class Buy(Feature):
    def execute(self, dto: CommandBuy) -> int:
        return dto.seat


@shop.interceptor(CommandBuy)
def two_purchases_a_minute(dto: CommandBuy, call_next: CallNext[int]) -> int:
    with per_buyer:
        return call_next(dto)


with shop.context({"user_id": "ana"}):
    assert shop(CommandBuy(seat=1)) == 1
    assert shop(CommandBuy(seat=2)) == 2
    try:
        shop(CommandBuy(seat=3))                        # not run: refused at once
    except RateLimited as refused:
        assert refused.retry_after == timedelta(seconds=30)
with shop.context({"user_id": "bob"}):
    assert shop(CommandBuy(seat=3)) == 3                # a count of his own

at[0] += timedelta(seconds=30)
with shop.context({"user_id": "ana"}):
    assert shop(CommandBuy(seat=4)) == 4                # her next turn came
```

### Waited for: somebody else's quota

```python
import asyncio

slept: list[float] = []


def sleeping(seconds: float) -> None:                  # what a synchronous call waits with
    slept.append(seconds)
    at[0] += timedelta(seconds=seconds)


quota = RateLimiter(
    "bank",
    10,
    per=timedelta(seconds=1),                           # ten a second
    wait=timedelta(seconds=5),                          # a call waits up to five seconds
    store=store,
    clock=lambda: at[0].timestamp(),
    sleep=sleeping,                                     # time.sleep when not given
)


class BankClient:                                       # the adapter is given it, as a circuit is
    def __init__(self, rate_limiter: RateLimiter) -> None:
        self.rate_limiter = rate_limiter

    def send(self, payment: str) -> str:
        with self.rate_limiter:
            return payment                              # the call to the bank goes here


client = BankClient(quota)
sent = [client.send(f"P-{number}") for number in range(12)]

assert len(sent) == 12                                  # none failed
assert slept == [0.1, 0.1]                              # ten at once, then one every 0.1 s
```

A coroutine waits without holding the event loop:

```python
quota_of_coroutines = RateLimiter(
    "bank-async", 10, per=timedelta(seconds=1), wait=timedelta(seconds=5)
)


@quota_of_coroutines
async def send_later(payment: str) -> str:
    return payment


async def send_all() -> list[str]:
    return [await send_later(f"P-{number}") for number in range(11)]   # the last one awaits 0.1 s


assert len(asyncio.run(send_all())) == 11
```

### Watched before it refuses

```python
from sincpro_framework.observability.metrics import metrics
from sincpro_framework.observability.metrics.adapters.in_memory import InMemoryRecorder

watching = RateLimiter("checkout", 1, per=timedelta(minutes=1), enforce=False, store=store)

recorder = InMemoryRecorder()
with metrics.using(recorder):
    assert [watching.call(lambda: "made") for _ in range(3)] == ["made"] * 3

assert recorder.totals("sincpro.rate_limiter.refusals") == {
    (("sincpro.enforced", "false"), ("sincpro.limiter", "checkout")): 2
}
```

## Reference

### `RateLimiter(name, limit, per=…)` (`sincpro_framework.infrastructure.rate_limiter`)

| Option | Default | Effect |
|---|---|---|
| `name` | | The limit. The same name is the same count for whoever shares the store |
| `limit`, `per` | | So many calls at once, and then one every `per / limit` |
| `by` | `None` | A key of the context, each of its values with a count. A call that has none shares one with the others that have none |
| `wait` | none | How long a call may wait for its turn before it is refused |
| `enforce` | `True` | With `False` it only counts |
| `store` | the context's | A `KeyValueStore`, for a script or a test |
| `clock`, `sleep` | `time.time`, `time.sleep` | A test's own |

| Used as | |
|---|---|
| `with limiter:`, `async with limiter:` | A block |
| `@limiter` | A function, a method, a coroutine or a generator |
| `limiter.call(function, …)` | One call |
| `limiter.admit()` | Only the turn |

### What a refused caller gets

`RateLimited` has the kind `exhausted` and its `retry_after`, a second at least. Over HTTP it is a 429
with `Retry-After`, a [pipeline](../pipelines.md) and a [queue](../../entrypoints/queue.md) run the step
again after it, and the generated clients know how long to wait.

### What is measured

`sincpro.rate_limiter.refusals`, by `sincpro.limiter` and by `sincpro.enforced`: `false` for the ones a
limiter that only watches let through. See [metrics](../metrics.md).

### Beside a circuit breaker

The limiter goes outside: `with quota, circuit:`. A call it refuses never reaches the
[circuit](circuit-breaker.md), which counts only what the bank answered.

## What it does not do

- **It is no ceiling for the whole service.** A count that every caller shares is one key that every
  replica writes, and under heavy traffic they wait for each other. That limit belongs at the edge.
- **It counts calls, not what they cost.** One that reads a row and one that exports a year weigh the
  same. Give the second a limit of its own.
- **It gives no turn back.** A call that failed took its place, and so did one that was cancelled while it
  waited.
- **It trusts the clock of each replica.** Clocks a second apart let a second's worth more through.

[Implementation](../../../sincpro_framework/infrastructure/rate_limiter/rate_limiter.py) ·
[Tests](../../../tests/infrastructure/rate_limiter/test_rate_limiter.py) ·
[Circuit breaker](circuit-breaker.md) · [HTTP client](http-client.md)
