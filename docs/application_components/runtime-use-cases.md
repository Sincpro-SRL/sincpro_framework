# Load use cases while the service runs

A use case can be in a table instead of in a file. The service reads it, loads it beside the ones of the code and
answers with it, without being deployed again. It has the same Command, the same Response and the same bus.

## The problem: the discount that needed a release

A product is installed for forty customers. One wants the invoices under 100 to have no tax. It is three lines of code,
and to have them in production somebody makes a branch, waits for the review, publishes a release and updates the forty,
although one asked for it.

The other way out is known too. A text with a formula in a table, which the program evaluates. It begins as
`total * 0.9`, and two years later it is a program inside of a text, with no tests, no version and no trace of who
changed it.

## The engineering concept

- **Two versions, and a change in one step.** The new one is prepared beside the one that is answering. When it is whole,
  it takes its place. It is what is done with servers in a
  [blue-green deployment](https://martinfowler.com/bliki/BlueGreenDeployment.html), and what Erlang does with
  [a module](https://www.erlang.org/doc/system/code_loading.html): who was in the old one finishes there.
- **What is stored is source.** It is read, reviewed and tested as the rest.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| A release | The code, for everybody | The safest, and the one to use when there is time |
| [Feature toggles](https://martinfowler.com/articles/feature-toggles.html) | All the variants are in the code, and a setting chooses | They are changed with no release. A new variant does need it |
| Formulas, or an engine of rules | A small language, evaluated | Whoever writes them cannot break anything. They fall short, and then they grow |
| Code in the database ([Studio](https://www.odoo.com/documentation/18.0/applications/studio.html) and its server actions, in Odoo; [the code node](https://docs.n8n.io/code/code-node/) of n8n) | A text run with some names given to it | Immediate. It has no contract of what it receives and answers, and it is tested by using it |

## How Sincpro does it, and why

- **It is a module of Python with one Feature or one ApplicationService.** Its Command says what it receives. It is
  copied to a file and tested as any other.
- **It is on the same bus.** The interceptors, the permissions, the traces and the metrics are the ones of the context. It
  uses the dependencies that are registered, and calls the use cases of the code.
- **A generation is built whole or not at all.** What does not compile, does not say its Command or answers one that is
  already answered is refused, and the bus that was answering goes on.
- **Replacing one of the code has to be said.** With `replaces="module.Class"`. It does not happen by using the same name.
- **A call ends where it began.** It takes the current bus once. A change in the middle does not touch it.

```mermaid
sequenceDiagram
    participant Author
    participant Registry as BusRegistry
    participant Store
    participant Now as Generation 1, answering
    participant Next as Generation 2
    Author->>Registry: put(quote, version 2)
    Registry->>Next: the code of the bus, and what is stored with the new one
    alt it loads
        Registry->>Store: save
        Registry->>Registry: the current one is generation 2
        Note over Now: the calls that were inside finish here
    else it does not
        Registry-->>Author: UseCaseRefused, with the line
        Note over Now: it goes on as if nothing had happened
    end
```

## Executable example

### The bus in code

```python
from decimal import Decimal

from sincpro_framework import DataTransferObject, Feature, BoundedContext


class CommandComputeTax(DataTransferObject):
    amount: Decimal


class ResponseComputeTax(DataTransferObject):
    tax: Decimal


billing = BoundedContext("billing", log_after_execution=False)


@billing.feature(CommandComputeTax)
class ComputeTax(Feature):
    def execute(self, dto: CommandComputeTax) -> ResponseComputeTax:
        return ResponseComputeTax(tax=dto.amount * Decimal("0.13"))
```

### A stored use case

It is a module like any other, with its Command, its Response and one handler. Only it is in a store and not in a file:

```python
from sincpro_framework.plugins.runtime_use_cases import BusRegistry, InMemoryUseCases, RuntimeUseCase

QUOTE = '''
from decimal import Decimal

from sincpro_framework import DataTransferObject, Feature


class CommandQuote(DataTransferObject):
    amount: Decimal


class ResponseQuote(DataTransferObject):
    total: Decimal


class Quote(Feature):
    def execute(self, dto: CommandQuote) -> ResponseQuote:
        return ResponseQuote(total=dto.amount * Decimal("1.13"))
'''

store = InMemoryUseCases()
store.save(RuntimeUseCase(name="quote", source=QUOTE))
registry = BusRegistry(billing, store)

quoted = registry.execute("billing.CommandQuote", {"amount": 100})
assert quoted.total == Decimal("113.00")
assert registry.current(CommandComputeTax(amount=Decimal("100")), ResponseComputeTax).tax == Decimal("13.00")
```

### A new version, swapped in whole

It is checked before it is saved, and what does not load leaves everything as it was:

```python
from sincpro_framework.plugins.runtime_use_cases import exceptions

draft = RuntimeUseCase(name="quote", source=QUOTE.replace("1.13", "1.16"), version=2)
registry.check(draft)
store.save(draft)

before = registry.current
assert registry.reload()
assert registry.generation == 2
assert registry.execute("billing.CommandQuote", {"amount": 100}).total == Decimal("116.00")
assert not registry.reload()
answering = registry.current

try:
    registry.check(RuntimeUseCase(name="quote", source="class Quote(Feature)\n", version=3))
except exceptions.UseCaseRefused as refused:
    assert "quote v3" in str(refused) and "line 1" in str(refused)
assert registry.current is answering and registry.generation == 2
```

`put` does the three things together, checking, saving and swapping:

```python
registry.put(RuntimeUseCase(name="quote", source=QUOTE.replace("1.13", "1.15"), version=4))
assert registry.execute("billing.CommandQuote", {"amount": 100}).total == Decimal("115.00")

try:
    registry.put(RuntimeUseCase(name="quote", source="class Quote(Feature)\n", version=5))
except exceptions.UseCaseRefused:
    pass
assert store.active()[0].version == 4 and not registry.reload()
assert [(one.name, one.version) for one in registry.in_force] == [("quote", 4)]
```

In the CI of the service, whether everything stored still loads with the code of the new release:

```python
assert registry.check_all() == []
```

### One that calls the code, and one that replaces it

What replaces a handler of the code has to say which one:

```python
CHECKOUT = f'''
from decimal import Decimal

from sincpro_framework import ApplicationService, DataTransferObject

from {__name__} import CommandComputeTax


class CommandCheckout(DataTransferObject):
    amount: Decimal


class ResponseCheckout(DataTransferObject):
    total: Decimal


class Checkout(ApplicationService):
    def execute(self, dto: CommandCheckout) -> ResponseCheckout:
        tax = self.feature_bus.execute(CommandComputeTax(amount=dto.amount)).tax
        return ResponseCheckout(total=dto.amount + tax)
'''

TAX_WITH_EXEMPTION = f'''
from decimal import Decimal

from sincpro_framework import Feature

from {__name__} import CommandComputeTax, ResponseComputeTax


class ComputeTaxWithExemption(Feature):
    def execute(self, dto: CommandComputeTax) -> ResponseComputeTax:
        rate = Decimal("0") if dto.amount < 100 else Decimal("0.13")
        return ResponseComputeTax(tax=dto.amount * rate)
'''

store.save(RuntimeUseCase(name="checkout", source=CHECKOUT))
store.save(RuntimeUseCase(name="tax", source=TAX_WITH_EXEMPTION, replaces=f"{__name__}.ComputeTax"))
registry.reload()

small = registry.execute("billing.CommandCheckout", {"amount": 50})
assert small.total == Decimal("50")
```

Turning it off gives the word back to the one in the code:

```python
store.save(RuntimeUseCase(name="tax", source=TAX_WITH_EXEMPTION, version=2, active=False, replaces=f"{__name__}.ComputeTax"))
registry.reload()
assert registry.execute("billing.CommandCheckout", {"amount": 50}).total == Decimal("56.50")
```

### Where they are stored

A table that every replica reads:

```python
from sqlalchemy import MetaData

from sincpro_framework.data_layer.orm import Database
from sincpro_framework.plugins.runtime_use_cases.database_store import (
    DatabaseUseCases,
    use_case_table,
)

metadata = MetaData()                                   # the context's tables
use_cases = use_case_table(metadata)                    # "runtime_use_case"; name it per context
database = Database("sqlite:///billing.sqlite3")
metadata.create_all(database.engine)                    # a migration, in a service

one_replica = BusRegistry(billing, DatabaseUseCases(database, use_cases))
other_replica = BusRegistry(billing, DatabaseUseCases(database, use_cases))

one_replica.store.save(RuntimeUseCase(name="quote", source=QUOTE))
other_replica.reload()
assert other_replica.execute("billing.CommandQuote", {"amount": 100}).total == Decimal("113.00")
```

Or a store of your own, which answers the active ones and saves one:

```python
from sincpro_framework.plugins.runtime_use_cases import UseCaseStore


class DictUseCases(UseCaseStore):
    def __init__(self, *use_cases: RuntimeUseCase) -> None:
        self.stored = {use_case.name: use_case for use_case in use_cases}

    def active(self) -> list[RuntimeUseCase]:
        return [use_case for use_case in self.stored.values() if use_case.active]

    def save(self, use_case: RuntimeUseCase) -> None:
        self.stored[use_case.name] = use_case


listed = BusRegistry(billing, DictUseCases(RuntimeUseCase(name="quote", source=QUOTE)))
assert listed.execute("billing.CommandQuote", {"amount": 10}).total == Decimal("11.30")
```

## Reference

| Name | What it does |
|---|---|
| `RuntimeUseCase(name, source, version=1, active=True, replaces=None)` | A stored use case. One for each name: saving it again is its new version |
| `BusRegistry(billing, store)` | The bus of the code with what is stored. It reads nothing until the first call |
| `registry.execute("billing.CommandQuote", {...})` | Builds the Command by its name and executes it, on the current generation |
| `registry.current` | The bus that is answering, for code that has the class of the Command |
| `registry.check(use_case)` | Builds the generation it would be in, and lets it go. `UseCaseRefused` says what failed |
| `registry.put(use_case)` | Checks it, saves it and swaps, in one step |
| `registry.reload()` | Reads the store. `True` when there was something new and it was swapped in |
| `registry.check_all()` | What is stored and no longer loads, one error for each |
| `registry.in_force`, `registry.generation` | What is loaded, and how many times it changed |
| `UseCaseStore` | The port of a store: `active()` and `save(use_case)`. There is one in memory, `InMemoryUseCases`, and one in a table, `DatabaseUseCases` |

## What it does not do

- **It does not protect from who writes it.** It is code with every permission of the process. Who may write in that table
  may do anything, so saving one is a use case with its own [permission](identity/README.md), and somebody reviews it.
- **It does not tell the other replicas.** Each one swaps when it calls `reload()`: in a [loop](../entrypoints/workers.md)
  every minute, or when it hears an event.
- **It does not publish routes.** A gateway shows the bus of the code. A use case of the code receives the name and the
  values, and calls `registry.execute`.
- **It does not change tables.** Data that is new needs a [migration](../core/persistence/migrations.md).

[Implementation](../../sincpro_framework/plugins/runtime_use_cases/) ·
[Tests](../../tests/plugins/runtime_use_cases/) · [Generations of a bus](../core/execution.md) ·
[Compose a context](../core/composition.md)
