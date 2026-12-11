# Composition and extension

Register handlers and adapters on the context that owns them. A handler replacement changes the implementation of an existing operation. A dependency replacement changes what that implementation calls. A fresh bus lets composition and tests control the registrations they inherit. These mechanisms have different effects on identity, scope and public exposure.

## Why bind a provider outside the handler?

Consider the same price lookup in a unit test and a deployed service. The business question and DTO stay the same. Only the source of prices changes. Registration at the bounded context gives the host a single place to make that choice. Replace the handler when the application decision changes and the dependency when its implementation changes.

Prefer dependency injection for a provider exchange. Use an interceptor when several operations need the same execution policy. Use a handler replacement only when ownership of the registered operation and its replacement is explicit. Read [execution](execution.md) before modifying registrations after the first call.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### What a module is

```python
from typing import Any

from sincpro_framework import CallNext, DataTransferObject, Feature, UseFramework


class CommandQuote(DataTransferObject):
    amount: int


class ResponseQuote(DataTransferObject):
    total: int


class RateLimited(Exception):
    pass


def new_shop() -> UseFramework:
    shop = UseFramework("shop", log_after_execution=False)

    @shop.feature(CommandQuote)
    class Quote(Feature):
        def execute(self, dto: CommandQuote) -> ResponseQuote:
            return ResponseQuote(total=dto.amount)

    return shop


class RateLimit:
    """At most `limit` executions of the Commands it is given, across every generation of the
    bus — the count lives here, in the module, never in a handler."""

    def __init__(self, limit: int, *commands: type) -> None:
        self.limit = limit
        self.commands = commands
        self.calls = 0

    def attach(self, bus: UseFramework) -> None:
        @bus.interceptor(*self.commands, sequence=5)
        def rate_limit(dto: Any, call_next: CallNext[Any]) -> Any:
            self.calls += 1
            if self.calls > self.limit:
                raise RateLimited(f"more than {self.limit} calls")
            return call_next(dto)
```

```python
shop = new_shop()
shop.extend(RateLimit(2, CommandQuote).attach)

assert shop(CommandQuote(amount=10), ResponseQuote).total == 10
assert shop(CommandQuote(amount=20), ResponseQuote).total == 20
try:
    shop(CommandQuote(amount=30))
    raise AssertionError("the third call should have been limited")
except RateLimited:
    pass
```

### Installing it before or after the bus was built

```python
shop = new_shop()
assert shop(CommandQuote(amount=10), ResponseQuote).total == 10     # built here


class Bolivia:
    """The tax rules of a country, in the place of the generic quote."""

    def __init__(self, rate_percent: int) -> None:
        self.rate_percent = rate_percent

    def attach(self, bus: UseFramework) -> None:
        generic = bus.handler_of(CommandQuote)
        rate = self.rate_percent

        @bus.feature(CommandQuote, replaces=generic)
        class TaxedQuote(Feature):
            def execute(self, dto: CommandQuote) -> ResponseQuote:
                return ResponseQuote(total=dto.amount + dto.amount * rate // 100)


shop.extend(Bolivia(13).attach)

assert shop(CommandQuote(amount=100), ResponseQuote).total == 113
```

### Replacing an adapter

```python
class MemoryRates:
    def rate(self) -> int:
        return 10


class RemoteRates:
    def rate(self) -> int:
        return 15


class CommandRate(DataTransferObject):
    pass


class ResponseRate(DataTransferObject):
    rate: int


rates = UseFramework("rates", log_after_execution=False)
memory = MemoryRates()
rates.add_dependency("rates", memory)


@rates.feature(CommandRate)
class Rate(Feature):
    rates: MemoryRates

    def execute(self, dto: CommandRate) -> ResponseRate:
        return ResponseRate(rate=self.rates.rate())


assert rates(CommandRate(), ResponseRate).rate == 10

rates.add_dependency("rates", RemoteRates(), replaces=memory)

assert rates(CommandRate(), ResponseRate).rate == 15
```

### Proving a module in its own CI

```python
def test_the_rate_limit_refuses_the_call_over_its_limit() -> None:
    bus = new_shop()
    bus.extend(RateLimit(1, CommandQuote).attach)

    bus(CommandQuote(amount=1))
    try:
        bus(CommandQuote(amount=2))
        raise AssertionError("the limit should have refused it")
    except RateLimited:
        pass


test_the_rate_limit_refuses_the_call_over_its_limit()
```
