# Composition and extension

A bounded context is put together in one place: its bus, what its use cases need, and the use cases. A
**module** is a function that registers something on that bus, so a country, a customer or a component can
add to a context, or change a part of it, without its code being touched. This page is about putting it
together and about extending it.

## The problem: a copy for each customer

The quote of the shop is the same for everybody, until a customer in Bolivia needs its tax and another one
a limit of calls. The first gets an `if country == "BO"` in the middle of the use case. The second gets a
branch of the repository. A year later there are six copies of the shop, each one with its own bugs, and
nobody knows which of them has the correction of last week. The tests have the same disease in small: to
run one without the bank, somebody writes `patch("shop.services.quote.requests.post")`.

## The engineering concept

- [Dependency injection](https://martinfowler.com/articles/injection.html) (Fowler): a class says what it
  needs, and somebody else, in one place, decides what it is given.
- A **composition root** is that place: as near as possible to where the program starts.
- An extension that registers itself is a *plugin*: the core offers the points where something can be
  added, and knows none of the ones that do it.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| A container by type (Spring, NestJS) | Annotations, and a graph resolved at the start | A lot for free. Who gave what is found by asking the container |
| `Depends` of FastAPI | An argument of the route | Clear in the web layer, and only there |
| Inheritance by name (`_inherit` of Odoo) | A module adds to a class of another | Anything can be extended, and so anything can break when it changes |
| [pluggy](https://pluggy.readthedocs.io/en/stable/), entry points | The core calls whoever answered | Good for tools. Each point has to be thought of before |

## How Sincpro does it, and why

- **A dependency has a name, and it is written down.** `add_dependency("prices", …)` is a line somebody can
  look for. There is no search by type and nothing is created in secret.
- **A module is a function of the bus.** `shop.extend(module.attach)` runs it on this bus, and again on
  each one `fresh()` makes. It uses the same decorators as the context, so there is nothing else to
  learn.
- **What takes the place of something names it.** `replaces=` receives the class or the object that is
  there now; without it, a name taken twice is refused. Of a use case, naming one that is not there is refused
  too: of two modules that replace the same one, neither would know of the other. Of a dependency, an
  interceptor or a hook, the log says so and the new one takes the place.
- **What runs in order has one rule for all.** Interceptors, hooks, error handlers and crons are placed with
  `sequence`, `before` and `after`, and a replacement keeps the place of what it replaced.
- **It is never too late.** What is registered after the first call answers from the next one, whole, and a
  call that is running finishes with what it began with.

```mermaid
flowchart TB
    Root["infrastructure/framework.py<br/>the root of the context"] --> Bus["shop bus"]
    Root -->|add_dependency| Prices["prices, repository, clock"]
    Services["services/*.py"] -->|feature, app_service| Bus
    Tax["module: the tax of a country"] -->|extend: replaces Quote| Bus
    Limit["module: a limit of calls"] -->|extend: interceptor| Bus
    Test["a test"] -->|"fresh(), then replaces prices"| Bus
```

## Executable example

### The context, and a module that adds to it

What the module needs to remember lives in the module: a handler is built again with each generation of
the bus.

```python
from typing import Any

from sincpro_framework import CallNext, DataTransferObject, Feature, BoundedContext


class CommandQuote(DataTransferObject):
    amount: int


class ResponseQuote(DataTransferObject):
    total: int


def new_shop() -> BoundedContext:
    shop = BoundedContext("shop", log_after_execution=False)

    @shop.feature(CommandQuote)
    class Quote(Feature):
        def execute(self, dto: CommandQuote) -> ResponseQuote:
            return ResponseQuote(total=dto.amount)

    return shop


class Audit:
    """Writes down each Command it is given, and what was answered."""

    def __init__(self, *commands: type) -> None:
        self.commands = commands
        self.written: list[tuple[str, Any]] = []

    def attach(self, bounded_context: BoundedContext) -> None:
        @bounded_context.interceptor(*self.commands, sequence=5)
        def audit(dto: Any, call_next: CallNext[Any]) -> Any:
            answer = call_next(dto)
            self.written.append((type(dto).__name__, answer))
            return answer


shop = new_shop()
audited = Audit(CommandQuote)
shop.extend(audited.attach)

assert shop(CommandQuote(amount=10), ResponseQuote).total == 10
assert audited.written == [("CommandQuote", ResponseQuote(total=10))]
```

### A module that changes a use case

```python
class CountryTax:
    """The quote with the tax of a country, in the place of the one without it."""

    def __init__(self, rate_percent: int) -> None:
        self.rate_percent = rate_percent

    def attach(self, bounded_context: BoundedContext) -> None:
        rate = self.rate_percent

        @bounded_context.feature(CommandQuote, replaces=bounded_context.handler_of(CommandQuote))
        class TaxedQuote(Feature):
            def execute(self, dto: CommandQuote) -> ResponseQuote:
                return ResponseQuote(total=dto.amount + dto.amount * rate // 100)


shop.extend(CountryTax(13).attach)                    # after the first call: from the next one

assert shop(CommandQuote(amount=100), ResponseQuote).total == 113
assert [name.rsplit(".", 1)[-1] for name in shop.replaced_for(CommandQuote)] == ["Quote"]
```

### A dependency in the place of another

```python
class CommandRate(DataTransferObject):
    pass


class ResponseRate(DataTransferObject):
    rate: int


class FixedRates:
    def __init__(self, rate: int) -> None:
        self.fixed = rate

    def rate(self) -> int:
        return self.fixed


rates = BoundedContext("rates", log_after_execution=False)
rates.add_dependency("rates", FixedRates(10))


@rates.feature(CommandRate)
class Rate(Feature):
    rates: FixedRates

    def execute(self, dto: CommandRate) -> ResponseRate:
        return ResponseRate(rate=self.rates.rate())


assert rates(CommandRate(), ResponseRate).rate == 10

of_a_test = rates.fresh()                             # the same registrations, on a bus of its own
of_a_test.add_dependency("rates", FixedRates(15), replaces=rates.deps.rates)
assert of_a_test(CommandRate(), ResponseRate).rate == 15
assert rates(CommandRate(), ResponseRate).rate == 10  # the service's is as it was
```

### A module, proved on its own

```python
def test_the_tax_is_added_to_the_quote() -> None:
    shop = new_shop()
    shop.extend(CountryTax(10).attach)

    assert shop(CommandQuote(amount=100), ResponseQuote).total == 110


test_the_tax_is_added_to_the_quote()
```

## Reference

### Putting it together

| Name | What it does |
|---|---|
| `billing.add_dependency(name, value, replaces=)` | What each handler reads as `self.<name>` |
| `billing.deps.<name>` | The one that is registered, from outside |
| `billing.extend(attach)` | Runs `attach(billing)`: what it registers is one extension, repeated whole on every `fresh()` |
| `billing.fresh()` | A bus with the same registrations and the same dependencies, not built |
| `billing.handler_of(Command)` | The class that answers it now: what `replaces=` receives |
| `billing.replaced_for(Command)` | Whose place it took |

### Where something can be added

| Point | Registered with | Page |
|---|---|---|
| Another answer to a Command | `@billing.feature(Command, replaces=)`, `@billing.app_service(…)` | [Use cases](features.md) |
| Around a use case | `@billing.interceptor(…)` | [Interceptors](interceptors.md) |
| What an error becomes | `billing.add_feature_error_handler(…)`… | [Failures](failures.md) |
| A value of the context | `@billing.context_provider(…)` | [Context](context.md) |
| When a record is read or written | `Hook` of the repository | [Hooks](persistence/hooks.md) |
| Fields of a record of another module | An extension of the entity | [Extensions](persistence/extensions.md) |
| When something started, ended or failed | `billing.on_start(…)`, `billing.on_completion(…)`, `billing.on_failure(…)` | [Signals](signals.md) |
| A task of the clock | `@crons.cron(…, replaces=)` | [Cron](../entrypoints/cron.md) |

### The order of several (`sequence`, `before`, `after`, `replaces`)

| Rule | |
|---|---|
| `before`, `after` | Are obeyed. A cycle is refused, and named |
| `sequence` | Among what they leave free, the lower goes first. 10 when nobody says |
| A tie | The order of registration |
| `replaces` | Takes the place, the sequence and the constraints of what it replaces |
| Naming one that is not registered | Is no error: it may be the one that was switched off |

## What it does not do

- **It finds no module by itself.** The project imports them and extends the bus, in the order it wants.
- **It does not separate a module from the context.** It runs inside, with everything at hand. What has to be
  kept apart is another [bounded context](../entrypoints/remote-contexts.md).
- **It does not check that a replacement keeps the promise.** Write it as a test both have to pass: the
  [contracts](../application_components/operate.md) are that, for the ports of the framework.
- **It opens and closes nothing.** A connection is opened by whoever creates it, and `fresh()` shares it.

[Bus](../../sincpro_framework/bounded_context.py) · [Order](../../sincpro_framework/common/ordering/placement.py) ·
[Tests](../../tests/core/bounded_context/) · [Where each file goes](application-architecture.md) ·
[Dependencies between contexts](../entrypoints/deployment.md)
