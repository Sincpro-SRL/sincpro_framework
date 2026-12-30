# Load use cases at runtime

A runtime definition supplies source for use cases that the deployment loads into the bus. The framework builds a replacement generation before it becomes the target of new executions. Existing clients still depend on the published operation identity and schema.

## Why replace a generation as a unit?

Operations can depend on one another. Replacing them one registration at a time could expose a mixture of old and new definitions to incoming calls. Building the replacement before activating it gives the bus a coherent dispatch surface. The host still owns compatibility for clients using the previous public contract.

Treat source supplied to this subsystem as executable code. Define who can write or activate it, how changes are reviewed and how deployments recover a prior generation. Validate the published contract and the handling of invalid definitions before activation.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### The bus in code

```python
from decimal import Decimal

from sincpro_framework import DataTransferObject, Feature, UseFramework


class CommandComputeTax(DataTransferObject):
    amount: Decimal


class ResponseComputeTax(DataTransferObject):
    tax: Decimal


billing = UseFramework("billing", log_after_execution=False)


@billing.feature(CommandComputeTax)
class ComputeTax(Feature):
    def execute(self, dto: CommandComputeTax) -> ResponseComputeTax:
        return ResponseComputeTax(tax=dto.amount * Decimal("0.13"))
```

### A stored use case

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

```python
assert registry.check_all() == []
```

### Calling the code, replacing the code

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

```python
store.save(RuntimeUseCase(name="tax", source=TAX_WITH_EXEMPTION, version=2, active=False, replaces=f"{__name__}.ComputeTax"))
registry.reload()
assert registry.execute("billing.CommandCheckout", {"amount": 50}).total == Decimal("56.50")
```

### Where use cases are kept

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

```python
from sincpro_framework.plugins.runtime_use_cases import UseCaseStore


class DictUseCases(UseCaseStore):
    def __init__(self, *use_cases: RuntimeUseCase) -> None:
        self.kept = {use_case.name: use_case for use_case in use_cases}

    def active(self) -> list[RuntimeUseCase]:
        return [use_case for use_case in self.kept.values() if use_case.active]

    def save(self, use_case: RuntimeUseCase) -> None:
        self.kept[use_case.name] = use_case


listed = BusRegistry(billing, DictUseCases(RuntimeUseCase(name="quote", source=QUOTE)))
assert listed.execute("billing.CommandQuote", {"amount": 10}).total == Decimal("11.30")
```
