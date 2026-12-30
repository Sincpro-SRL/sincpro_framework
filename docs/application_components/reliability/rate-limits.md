# Rate limiting

A rate limiter bounds requests or paces outbound calls under a key and policy. Choose a key that represents the resource, identity or provider quota being protected.

## What quantity does the limit protect?

A partner grants one quota to a service running on four replicas. Four independent process counters can each admit the full quota. Select the counter scope to match the partner account. For a per-customer limit, include the customer identity so one busy customer does not spend everyone else’s allowance.

When evaluating a limit applied across replicas, verify that all replicas share the intended counter and that bursts and retries consume the budget as configured.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### Refused at once: in front of a use case

```python
from datetime import UTC, datetime, timedelta

from sincpro_framework import CallNext, DataTransferObject, Feature, UseFramework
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

shop = UseFramework("rate-limited-shop", log_after_execution=False)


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

### Waited for: a dependency with a quota

```python
import asyncio

slept: list[float] = []


def sleeping(seconds: float) -> None:                  # what a synchronous call waits with
    slept.append(seconds)
    at[0] += timedelta(seconds=seconds)


siat = RateLimiter(
    "siat",
    10,
    per=timedelta(seconds=1),                           # ten a second
    wait=timedelta(seconds=5),                          # a call waits up to five seconds
    store=store,
    clock=lambda: at[0].timestamp(),
    sleep=sleeping,                                     # time.sleep when not given
)


class SiatClient:                                       # the adapter takes it, as a circuit
    def __init__(self, rate_limiter: RateLimiter) -> None:
        self.rate_limiter = rate_limiter

    def send(self, invoice: str) -> str:
        with self.rate_limiter:
            return invoice                              # the SOAP call goes here


client = SiatClient(siat)
sent = [client.send(f"F-{n}") for n in range(12)]

assert len(sent) == 12                                  # none failed
assert slept == [0.1, 0.1]                              # ten at once, then one every 0.1s
```

```python
siat_async = RateLimiter("siat-async", 10, per=timedelta(seconds=1), wait=timedelta(seconds=5))


@siat_async
async def send_later(invoice: str) -> str:
    return invoice


async def send_all() -> list[str]:
    return [await send_later(f"F-{n}") for n in range(11)]   # the eleventh awaits 0.1s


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
