# Features and ApplicationServices

A use case is a class with one method. It receives a DTO that says what is asked, and answers another one
with the result. A **Feature** does one thing that cannot be divided: reserve the stock, charge the card.
An **ApplicationService** puts Features together into something bigger: the checkout. How the bus runs
them is in [the execution](execution.md); this page is about writing them.

## The problem: a service of nine hundred lines

`OrderService` began with three methods. It has forty now, and a constructor with eleven arguments, of
which each method uses two. To test one discount, somebody builds a payment client. Two methods write
the same reservation with a small difference that nobody remembers the reason of. And when the queue
needs to reserve stock too, it imports the whole class, or it copies the method.

## The engineering concept

- The [Service Layer](https://martinfowler.com/eaaCatalog/serviceLayer.html) (Fowler) sets the boundary of
  an application: the operations it offers, apart from who calls them and from where data is stored.
- Written as one class per operation, each is a **use case interactor** of
  [Clean Architecture](https://blog.cleancoder.com/uncle-bob/2012/08/13/the-clean-architecture.html): it
  has the dependencies it uses, and its name says what it does.
- What it receives is a message, an object with a name, so it can be sent from a route, a queue or a test
  alike.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| A service class per entity | `OrderService.reserve()`, `.cancel()`… | Easy to find. It grows without end, and what it depends on is what any method needs |
| Logic in the models (Django, Active Record) | `order.reserve()` | Right for a rule of the order. A step that also charges a card has no place |
| One handler per message (MediatR, NestJS CQRS) | A class for each command | Small and apart. How two of them are combined is for each team to invent |
| Functions with their dependencies as arguments | `reserve(order, stock)` | The simplest. Each caller has to have the dependencies at hand |

## How Sincpro does it, and why

- **Two layers, and no more.** Features do, ApplicationServices orchestrate. An ApplicationService is given
  the bus of the Features and only that one, so two of them cannot call each other in circles, and a
  flow is read in one file.
- **A step is a use case too.** What an ApplicationService runs has its own identity, its span and its
  guards. It can be called alone, from a test or from a queue.
- **Dependencies are asked by name.** They are registered once, where the context is composed, and every
  handler reads them as `self.<name>`. A test puts another in their place.
- **One instance serves every call.** It is built with the bus and shared by every thread, so what belongs
  to a request lives in a local variable or in `self.context`, never on `self`.
- **What may change is said, not patched.** `replaces=` takes the place of a use case or of a dependency,
  and the log and the map of the service say who replaced whom. A name taken twice without it is refused.

```mermaid
flowchart LR
    Caller["Route, queue, cron, test"] -->|CommandCheckout| Checkout["Checkout<br/>ApplicationService"]
    Checkout -->|feature_bus: CommandReserve| Reserve["Reserve<br/>Feature"]
    Checkout -->|feature_bus: CommandCharge| Charge["Charge<br/>Feature"]
    Queue["Another caller"] -->|CommandReserve| Reserve
    Reserve --> Stock["self.stock"]
    Charge --> Card["self.card"]
```

## Executable example

### A Feature, and what puts it together with another thing

```python
from sincpro_framework import ApplicationService, DataTransferObject, Feature, BoundedContext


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


def new_shop() -> BoundedContext:
    shop = BoundedContext("shop-handlers", log_after_execution=False)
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
assert shop(CommandReserve(sku="A-1", quantity=1), ResponseReserve).reserved == 1    # alone, too
```

### What belongs to a request stays in the method

```python
def execute(self, dto):
    order = self.repository.get(dto.order_id)        # ✅ a local: this request's own
    self.order = order                               # ❌ shared with every concurrent request
```

### The bases of a bounded context

Each context declares its own `Feature` and `ApplicationService` once, with the dependencies it registers,
and its use cases inherit those. The editor then knows every `self.<name>`.

```python
from sincpro_framework import ApplicationService as _ApplicationService, Feature as _Feature


class ShopDependencies:                              # infrastructure/dependencies.py
    prices: Prices


class Feature(_Feature, ShopDependencies):           # infrastructure/framework.py
    """Base Feature of the shop."""


class ApplicationService(_ApplicationService, ShopDependencies):
    """Base ApplicationService of the shop."""


class CommandQuoteOne(DataTransferObject):
    sku: str


class ResponseQuoteOne(DataTransferObject):
    price: int


shop = new_shop()


@shop.feature(CommandQuoteOne)                       # services/quote_one.py
class QuoteOne(Feature):
    def execute(self, dto: CommandQuoteOne) -> ResponseQuoteOne:
        return ResponseQuoteOne(price=self.prices.unit_price(dto.sku))    # typed: Prices


assert shop(CommandQuoteOne(sku="A-1"), ResponseQuoteOne) == ResponseQuoteOne(price=10)
```

### Another dependency under the same name

```python
class RemotePrices:
    def unit_price(self, sku: str) -> int:
        return 12


shop = new_shop()
shop.add_dependency("prices", RemotePrices(), replaces=shop.deps.prices)

assert shop(CommandCheckout(sku="A-1", quantity=1), ResponseCheckout).total == 12
```

### Another use case in the place of one

The DTO is the same, so whoever calls it notices nothing. The new class is anything that answers it.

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

### One registered later

The first call builds the bus. What is registered afterwards answers from the next one, and a call that
is running finishes with what it started.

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

## Declare a value: a DTO or a dataclass

A value a project declares — a Command, an answer, a message, a setting, an item of any of them — is
a `DataTransferObject`: its fields are checked where it is built, it is written to JSON and read back
whole, and every wire publishes its schema. One that never changes is an
`ImmutableDataTransferObject`: two with the same values are equal, and it is a dictionary's key.

```python
from datetime import timedelta

from pydantic import ValidationError

from sincpro_framework import ImmutableDataTransferObject


class DeliverySlot(ImmutableDataTransferObject):
    warehouse: str
    length: timedelta = timedelta(hours=1)


morning = DeliverySlot.model_validate_json('{"warehouse": "north", "length": 7200}')
assert morning == DeliverySlot(warehouse="north", length=timedelta(hours=2))

booked = {morning: "ana"}
assert booked[DeliverySlot(warehouse="north", length=timedelta(hours=2))] == "ana"

shorter = morning.model_copy(update={"length": timedelta(minutes=30)})
assert (morning.length, shorter.length) == (timedelta(hours=2), timedelta(minutes=30))

try:
    DeliverySlot.model_validate({"warehouse": None})
except ValidationError as refused:
    assert refused.errors()[0]["loc"] == ("warehouse",)
```

Pydantic's options are given where the class is declared: `class Filters(DataTransferObject,
extra="forbid")` refuses a field it does not have.

A `@dataclass` is for what validation cannot do, or would undo:

| Use a dataclass for | Why |
|---|---|
| An entity, a domain event | The store maps the class itself, and builds it without calling `__init__` |
| An object that holds live ones — a session, a lock, a connection, a function, a class | There is nothing to validate, nor a JSON to write |
| One whose list or dict is shared with who gave it | A DTO holds a copy of each list and dict it is given: what is added to one is not seen in the other |
| A mutable one built hundreds of thousands of times — a row, a cell | With five fields it is built in 0.27 µs, a DTO in 0.64 µs; an immutable one costs the same either way (0.57 µs and 0.64 µs, CPython 3.12) |
| One read best without field names — `Increment(-1)`, `Role("clerk", "Clerk")` | A DTO is built by name only |
| A generic one that many signatures name — `Resolved[RestBinding]` | Pydantic builds a model for each type it is given, while the module is imported: 5 to 10 ms each on Python 3.12. In quotes, `"Resolved[RestBinding]"` is a type and nothing else |

## Reference

### Writing one

| Written | What it is |
|---|---|
| `class IssueInvoice(Feature)`, `execute(self, dto)` | The use case. What it answers is a DTO, a list, or nothing |
| `@billing.feature(Command)`, `@billing.app_service(Command)` | Registers it. A list of DTOs registers one class for several |
| `replaces=OtherClass` | In the place of the one registered now |
| `Feature[Command, Response, MyContext]` | Types `self.context`. The three parameters, or none |
| `preview(self, dto)` | What a [dry run](../application_components/dry-run.md) answers |

| On `self` | |
|---|---|
| `self.<name>` | Each dependency registered with that name |
| `self.context` | The [context](context.md) of this execution, as a mapping |
| `self.feature_bus` | In an ApplicationService only: `self.feature_bus(Command(…), Response)` |

### `BoundedContext`

| Name | What it does |
|---|---|
| `billing(dto, Response)` | Runs it. The second argument is for the type checker |
| `billing.add_dependency(name, value, replaces=)` | One name, one value. Taken twice without `replaces`, it is refused |
| `billing.deps.<name>` | A dependency, from outside of a handler |
| `billing.build_root_bus()` | Builds it now, so that a mistake in the wiring is told when the service starts |
| `billing.handler_of(Command)`, `.handlers()`, `.replaced_for(Command)` | Which class answers it; all of them; whose place it took |
| `billing.fresh()` | The same registrations again, not built: a test's own |
| `billing.extend(function)` | Registers a component whole, on this one and on each one `fresh()` makes |
| `billing.get_async_bus()` | `await` it from a coroutine: [asynchronous callers](async.md) |

### What is refused

| When | Raised |
|---|---|
| Two handlers for one DTO, with no `replaces` | `DTOAlreadyRegistered` |
| Two dependencies with one name | `DependencyAlreadyRegistered` |
| A DTO nobody answers. Almost always, a module that nobody imported | `UnknownDTOToExecute` |

## What it does not do

- **It opens no transaction.** Two Features that have to be stored together go inside a unit of work the
  ApplicationService opens: [transactions](persistence/transactions.md#join-and-commit).
- **It runs nothing at the same time.** `execute` is synchronous, and its steps go one after the other. For
  several at once, see [threads and the context](async.md).
- **It undoes nothing.** A card that was charged is not given back because the next step failed. That
  step is written, or the flow is a [pipeline](../application_components/pipelines.md) that starts where
  it stopped.
- **An ApplicationService does not call another one.** What two of them share is a Feature.

[Bases](../../sincpro_framework/sincpro_abstractions.py) · [Bus](../../sincpro_framework/bounded_context.py) ·
[Tests](../../tests/core/bounded_context/test_registering_and_executing.py) · [Execution](execution.md) ·
[Where each file goes](application-architecture.md)
