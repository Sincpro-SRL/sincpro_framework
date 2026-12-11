# Features and ApplicationServices

A Feature executes an operation for its bounded context. An ApplicationService coordinates Features and computes the result of a larger operation. Register an input DTO in exactly one layer. The Feature bus made available to an ApplicationService dispatches Features. Keep the domain invariant in the model and select the transaction in the use case that owns it.

Declare dependencies at composition time. Type them at their use site and replace them at that boundary in tests. Handler methods execute synchronously. Async callers use the [async bus](async.md). The wire identity derives from the context and operation names, so renaming an exposed DTO can break a consumer.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### Register a Feature and call it from an ApplicationService

The service calculates a total after reserving items through the Feature bus. The nested call remains a use case with an execution identity and can be exercised directly.

```python
from sincpro_framework import ApplicationService, DataTransferObject, Feature, UseFramework


class CommandReserve(DataTransferObject):
    sku: str
    quantity: int


class ResponseReserve(DataTransferObject):
    reserved: int


class CommandCheckout(DataTransferObject):
    sku: str
    quantity: int


class ResponseCheckout(DataTransferObject):
    reserved: int
    total: int


class Prices:
    def unit_price(self, sku: str) -> int:
        return 10


def new_shop() -> UseFramework:
    shop = UseFramework("shop-handlers", log_after_execution=False)
    shop.add_dependency("prices", Prices())

    @shop.feature(CommandReserve)
    class Reserve(Feature):
        def execute(self, dto: CommandReserve) -> ResponseReserve:
            return ResponseReserve(reserved=dto.quantity)

    @shop.app_service(CommandCheckout)
    class Checkout(ApplicationService):
        prices: Prices                               # a dependency, typed for the editor

        def execute(self, dto: CommandCheckout) -> ResponseCheckout:
            reserved = self.feature_bus(
                CommandReserve(sku=dto.sku, quantity=dto.quantity), ResponseReserve
            )
            return ResponseCheckout(
                reserved=reserved.reserved,
                total=reserved.reserved * self.prices.unit_price(dto.sku),
            )

    return shop


shop = new_shop()
assert shop(CommandCheckout(sku="A-1", quantity=3), ResponseCheckout) == ResponseCheckout(
    reserved=3, total=30
)
```

### Keep request state in the execution

The handler instance can serve concurrent calls in a bus generation. Store transient values in local variables or pass them to a dependency designed for scoped state.

```python
def execute(self, dto):
    order = self.repository.get(dto.order_id)        # ✅ a local: this request's own
    self.order = order                               # ❌ shared with every concurrent request
```

### Replace a registered handler explicitly

Keep the public operation identity when replacing an implementation. Check the input, response and exposed bindings for callers that still use it.

```python
shop = new_shop()
generic = shop.handler_of(CommandReserve)
assert generic is not None


@shop.feature(CommandReserve, replaces=generic)
class ReserveAtMostTwo(Feature):
    def execute(self, dto: CommandReserve) -> ResponseReserve:
        return ResponseReserve(reserved=min(dto.quantity, 2))


assert shop(CommandCheckout(sku="A-1", quantity=3), ResponseCheckout).reserved == 2
assert shop.replaced_for(CommandReserve) == (f"{generic.__module__}.{generic.__qualname__}",)
```

### Check a registration after the first build

This example demonstrates a registration made when there is already a generation. A subsequent call exercises the updated registration.

```python
class CommandRestock(DataTransferObject):
    sku: str


shop = new_shop()
shop(CommandReserve(sku="A-1", quantity=1))           # built here


@shop.feature(CommandRestock)
class Restock(Feature):
    def execute(self, dto: CommandRestock) -> ResponseReserve:
        return ResponseReserve(reserved=0)


assert shop(CommandRestock(sku="A-1"), ResponseReserve) == ResponseReserve(reserved=0)
```

### Bind an adapter by its dependency name

Define the interface expected by the handler and configure the implementation at composition time. Exercise the wiring through the normal dispatch path.

```python
class RemotePrices:
    def unit_price(self, sku: str) -> int:
        return 12


shop = new_shop()
shop.add_dependency("prices", RemotePrices(), replaces=shop.deps.prices)

assert shop(CommandCheckout(sku="A-1", quantity=1), ResponseCheckout).total == 12
```

### Give a bounded context typed local bases

Local handler bases let several use cases share a typed dependency vocabulary while they retain the framework’s execution path.

```python
from sincpro_framework import ApplicationService as _ApplicationService
from sincpro_framework import Feature as _Feature


class ShopDependencies:
    """What `dependencies.py` registers on the shop's bus, typed."""

    prices: Prices


class Feature(_Feature, ShopDependencies):
    """Base Feature of the shop."""


class ApplicationService(_ApplicationService, ShopDependencies):
    """Base ApplicationService of the shop."""


class CommandQuoteOne(DataTransferObject):
    sku: str


class ResponseQuoteOne(DataTransferObject):
    price: int


shop = new_shop()


@shop.feature(CommandQuoteOne)
class QuoteOne(Feature):
    def execute(self, dto: CommandQuoteOne) -> ResponseQuoteOne:
        return ResponseQuoteOne(price=self.prices.unit_price(dto.sku))    # typed: Prices


assert shop(CommandQuoteOne(sku="A-1"), ResponseQuoteOne) == ResponseQuoteOne(price=10)
```
