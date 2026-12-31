# Application architecture: DDD and hexagonal, the Sincpro way

Sincpro Framework is the **application layer** of a service built with Domain-Driven Design and
hexagonal architecture. This page is the architecture every Sincpro service shares: what each
layer holds, which way dependencies point, where a new file goes, what may cross a bounded
context, and how a service grows from one context to several services without rewriting its
use cases. The other pages specify one component each; this one says where each piece sits.

## The problem: every service invents its own shape

A payments service starts with a FastAPI route that validates a card, calls the processor and
writes a row. Then an import job charges cards too, and copies half of the route. An MCP tool
for an assistant copies the other half. The processor's client is built in three places, the
credit-limit check lives in two, and nobody can tell which module owns "a charge". Testing the
rule needs the web server and the processor's sandbox.

The next service has a different shape, because its author had different habits. A developer —
or an AI agent — moving between them relearns where things live every time, and a review cannot
say what is wrong because there was never a rule.

## The engineering concept

**Hexagonal architecture** ([Alistair Cockburn, Ports and Adapters](https://alistair.cockburn.us/hexagonal-architecture/))
puts the application at the center. What drives it (HTTP, a queue, a test) reaches it through
an inbound port; what it drives (a database, a processor, another service) sits behind an
outbound port, implemented by an adapter. Replacing a driver or a driven system never touches
the center.

**Domain-Driven Design** ([Eric Evans, *Domain-Driven Design*](https://www.domainlanguage.com/ddd/))
gives the center its shape: a [bounded context](https://martinfowler.com/bliki/BoundedContext.html)
owns a vocabulary and its rules; inside it, [aggregates](https://martinfowler.com/bliki/DDD_Aggregate.html),
entities and [value objects](https://martinfowler.com/bliki/ValueObject.html) hold the rules
([domain model](domain.md)); an application layer runs each use case against them.

## How the industry solves it, and the alternatives

| Approach | Where the use case lives | Trade-off |
|---|---|---|
| MVC frameworks (Django, Rails, Odoo models) | In views, controllers and model methods, next to HTTP and SQL | Fast to start; the rule is tied to one transport and to the database |
| Layered service architecture (Spring, NestJS services) | In service classes called by controllers | Clear layers, but each transport needs its controller and the wiring is per framework |
| Clean Architecture by hand | In interactors with ports and adapters the team writes | The right shape, rebuilt in every project, with its own conventions each time |
| Sincpro Framework | A `Feature` or `ApplicationService` on the bus of its bounded context | One shape for every service; transport, wiring, telemetry and access are supplied; requires following the conventions below |

## How Sincpro does it, and why

### A pragmatic, semantic reading

This is not textbook DDD or canonical hexagonal. It is a naming and layering system in which
**folder names express intent, not patterns**: anyone opening any Sincpro repository knows where
things live and why. Three principles decide every case:

1. **Semantics over convention.** `domain/` says more than `models/`; `charge_card.py` says more
   than `service.py`.
2. **Grow by evidence, not by anticipation.** No sub-folder, interface or abstraction before
   there is a concrete reason: several files, several implementations, several consumers.
   Premature structure is noise the next developer copies.
3. **Separate by vocabulary.** The first split is business logic versus software-engineering
   concerns, not internal versus external.

What the framework is not:

- **Not a web framework.** REST, JSON-RPC, gRPC, MCP and queues are optional
  [entrypoints](../entrypoints/README.md) that read the bus. The domain never imports them.
- **Not an ORM.** Persistence is a port, the repository, with SQLAlchemy behind an extra
  ([persistence](persistence/README.md)).
- **Not a service locator.** Dependencies are registered once per context and injected as
  attributes; a use case never fetches a client from a global.
- **Not a place for transport logic.** No status codes or exception handlers in a use case: a
  `DomainError` declares its kind once and every wire maps it ([failures](failures.md)).

### One object per bounded context

A `BoundedContext` **is** the application layer of one bounded context and its only door. A route,
an MCP tool, a cron, a test and another context all execute the same DTO on it, and its **bus** —
what takes each DTO to the use case that answers it — gives every execution the same validation,
context, access checks, interceptors, span and error report. A `Feature` answers one use case; an
`ApplicationService` composes Features of the same bounded context that succeed or fail together
([Features and ApplicationServices](features.md)).

Three words, one thing each:

| Word | What it is | In the code |
|---|---|---|
| Bounded context | A part of the business with its own vocabulary, rules and data | `BoundedContext("billing")`; `bounded_context` where one is received, or its name |
| Context | What is known of what is running, and where what outlives it is saved ([the context](context.md)) | `use_context()`, `self.context`, `billing.context(...)` |
| Bus | What takes a DTO to the use case that answers it, inside a bounded context | `self.feature_bus` |

### The layers and the direction of dependencies

| Layer | Holds | May import |
|---|---|---|
| `domain/` | Aggregates, value objects, DTOs shared by several use cases, ports the use cases call, pure rules, policy constants | Its own `domain/`, a lower context's `domain/`, `sincpro_framework.ddd` |
| `adapters/` | One module per external system or replaceable mechanism: a client, a repository, a classifier | `domain/`; never a different adapter module |
| `services/` | One file per use case: its Command, its Response and its handler | `domain/`, the context package (its bus and bases), other services' **DTOs only** |
| `infrastructure/` | Wiring: `framework.py`, `dependencies.py`, tables, logger | Everything inside the context |
| `<bounded_context>/settings.py` | The context's typed settings ([settings](settings.md)) | `common/settings.py`, the framework |
| `entrypoints/` | Gateways over the buses | The buses and their DTOs; nothing imports `entrypoints/` |

Dependencies point inward: `entrypoints → bus → services → domain`. Adapters implement what the
domain declares, and `infrastructure/` is the only place that chooses which adapter a context
gets. Contexts form an acyclic graph and `common/` imports no sibling.

```mermaid
flowchart LR
    Callers["HTTP · MCP · RPC · gRPC · queue · cron · test · another context"] --> Gateway["entrypoints/: gateways"]
    Gateway -->|"billing(Command, Response)"| Bus["BoundedContext: context · access · interceptors · span · errors"]
    Bus --> Feature["services/: Feature"]
    Bus --> AppService["services/: ApplicationService"]
    AppService -->|"self.feature_bus(...)"| Feature
    Feature --> Domain["domain/: aggregates, value objects, rules, ports"]
    Feature -->|"self.processor"| Adapter["adapters/: implements the port"]
    Adapter --> Outside["database · processor · another service"]
    Wiring["infrastructure/: dependencies.py chooses the adapters"] -.-> Bus
```

### Where a file goes: the one decision

Ask in order and stop at the first yes. Anything that fits none of them is a question to ask,
not a fourth kind of service to invent.

1. **Pure vocabulary or a rule, no I/O?** `domain/`, on the type it constrains: a method of the
   entity, aggregate or value object, never a loose module-level function. In `common/domain/`
   when two contexts need it and neither owns it.
2. **I/O against an external system, or a mechanism whose replacement changes results?** An
   adapter in `adapters/`, registered in `dependencies.py`.
3. **One atomic operation?** A `Feature`: one file in `services/` with the Command, the
   Response and the handler.
4. **Two or more use cases that succeed or fail together?** An `ApplicationService`, executing
   their Commands on `self.feature_bus`.
5. **A new vocabulary with its own lifecycle?** A new bounded context, with its own bus.
6. **A new way to reach use cases that exist?** An exposure decorator on the handler and a
   gateway in `entrypoints/`, never a new use case.

### `domain/` is what things are; `adapters/` is how things get done

The test: **would replacing it with something equivalent change business behaviour?** Yes, it
is an adapter. No, and it is wiring, it is infrastructure.

| Module | Layer | Why |
|---|---|---|
| Aggregates, value objects, DTOs shared by use cases | `domain/` | Vocabulary |
| Policy constants and thresholds | `domain/` | The business decides them; a mechanism applies them |
| Invariants and rules | `domain/`, as a method of their model | The rule belongs to the thing it constrains |
| A detector, classifier, encoder or numerical kernel | `adapters/` | Swap it and the results change, even with no I/O |
| A repository implementation, a client, a store | `adapters/` | Always |
| Bus wiring, dependencies, tables, observability | `infrastructure/` | Swap it and nothing about the business changes |

"Pure" is not the test; replaceability with business consequences is. A thousand lines of
computation with no I/O is still an adapter.

### Ports only when they earn it, and next to their consumer

An interface, ABC or `Protocol` with a single implementation is noise: a direct class is
enough. A port appears when there are **two implementations, or a test double that is a real
consumer**. It lives with whoever **calls** it:

| Who calls it | Where it lives |
|---|---|
| A use case or the domain | `domain/`: it is a port, part of the vocabulary |
| Only an adapter: the contract a facade holds its implementations by | `adapters/<module>/`, beside the facade |

With the mechanism behind a port, `dependencies.py` is the only file that chooses: a vendor
library, a legacy implementation or a faster rewrite arrives as a second adapter and no Feature
changes.

### One adapter module, one facade; Features orchestrate

An adapter module is the first folder under `adapters/`. Its files may import each other; it
exposes **one facade**, which is what `dependencies.py` registers and Features call. Two adapter
modules never import each other: a Feature composes them, and the record they exchange lives in
`domain/`.

An adapter answers **one thing well**: charge a token, classify a column, fetch a record. The
Feature walks the collection, sequences the calls and attaches identity, where the work is traced
and reusable. A loop buried in an adapter is orchestration nobody sees.

### Bounded contexts: a layered graph, and the extraction test

Contexts form a chain, each depending only on more foundational ones (`sales → catalog → common`).
A context may import a lower context's `domain/`, and reaches its **use cases** through its bus,
injected as a dependency (`add_dependency("common", common)`, then `self.common(Command(...),
Response)`), never by importing its services or adapters.

**The extraction test settles every boundary:** could this context be lifted into its own
service, taking only it and the layers below? If so, the boundary is real. A DTO that crosses an
edge becomes a wire contract on the day of the split, so it stays in the **producing** context.
Two or three DTOs flowing one way is a contract; a dozen, or imports both ways, means the split
is in the wrong place: fix the model, not the imports.

**`common/` is for the genuinely universal.** Something goes there only when two contexts use
it, mean the same thing by it, and would change it together. `SaleCustomer` and `B2BCustomer`
overlap in fields, not in meaning: duplicating them is correct, not debt. Two young contexts that
look alike are the strongest pull toward a shared model, and the moment it is most wrong.

### The shape of a service

Three layouts, one per kind of repository; a repository follows one and never mixes them. The
use-case folder is always `services/`.

| Variant | When | Layout |
|---|---|---|
| Several contexts (primary) | A service with several vocabularies | `my_service/domains/<bounded_context>/`, `domains/common/`, `entrypoints/` at the root |
| Several contexts, SDK | A library other services import in-process | `my_sdk/apps/<bounded_context>/`, `apps/common/`, no entrypoints |
| One context | Truly one vocabulary | `my_sdk/{infrastructure,adapters,domain,services}/` with one bus |

```text
my_service/
  conf/my_service.yml            # the one settings document
  domains/
    common/                      # foundational context; a bus when it has use cases
    payments/
      __init__.py                # 1. the bus, 2. from . import services
      settings.py                # PaymentsSettings
      infrastructure/
        dependencies.py          # PaymentsDependencyContextType + register_dependencies
        framework.py             # typed Feature / ApplicationService + config_payments_framework
        tables.py                # its tables and Active Record bindings — when it persists
        hooks.py                 # the repository hooks it collects — when it has hooks
        access.py                # register_access(): row and field access — when guarded
      services/
        __init__.py              # imports every use-case module
        tokenize_card.py         # CommandTokenizeCard + ResponseTokenizeCard + TokenizeCard
        pay_with_card.py         # an ApplicationService composing Features
      domain/charge.py           # only when there is vocabulary
      adapters/cybersource.py    # only when it talks to its own system
  entrypoints/http/app.py        # optional: gateways over the buses
```

`infrastructure/` and `services/` always exist; `domain/` and `adapters/` only when something
goes in them. No `utils/`, `helpers/`, `models/`, `use_cases/` or empty folders.

**Where each rule lives.** A reader looking for a rule opens one file, the same in every
context:

| Rule | Lives in | Why there |
|---|---|---|
| What the business allows: an invariant of an entity | `domain/<entity>.py`, or a `before_save` hook in `infrastructure/hooks.py` | It holds whoever writes |
| Who may call a use case (`requires`, `authenticated`, open on purpose) | On the use case, in `services/<use_case>.py` | It is part of what the use case is |
| Which records and fields a caller reads and writes on every call (`record_rule`, `field_rule`) | `infrastructure/access.py`, one `register_access()` the context's `framework.py` calls | One place per context lists everything its guard filters |
| Which records a caller reads inside one use case only (`record_rule(…, within=…)`) | Beside that use case, in `services/<use_case>.py` | It names the use case's Command; `infrastructure/` never imports `services/` |

Write each `record_rule` / `field_rule` call out in `access.py` rather than behind a helper
shared by every context: the architecture map points at the line that declares each rule
(`declared_at`), and that line should read as the rule.

**The bootstrap order is load-bearing:** the bounded context is created and its dependencies
registered; then `services` is imported, so each decorator registers against that instance; then
what needs the handlers (access rules, interceptors, error handlers); gateways last. A registration
made after its bus was built answers from the next execution, and a mistake in it waits until then.

### The non-negotiables

1. Every use case is a `Feature` or an `ApplicationService` on its context's bus.
2. A use case is reused by executing its DTO on the injected bus; another service imports only
   its DTOs.
3. `domain/` is vocabulary and pure rules, each rule on the type it constrains.
4. Dependencies are named components registered in `infrastructure/dependencies.py`.
5. One bus per bounded context, created before `services/` is imported.
6. `self` holds only injected dependencies: one handler instance serves every call on every
   thread, and request data lives in locals.
7. `entrypoints/` builds gateways; it never registers a use case or creates a bus.

`layer_violations` checks the import rules in a test (see [Reference](#reference)).

### Place the rule before choosing the transport

Hexagonal architecture gives the application a boundary. A **port** expresses an operation
in the vocabulary its caller needs. An **adapter** translates between that operation and a
particular protocol, provider or storage engine. An inbound adapter might turn HTTP into a
command. An outbound adapter might turn a request for an exchange rate into a vendor API
call and translate the answer into the currency and amount Billing understands.

| Responsibility | Example | Sincpro implementation |
|---|---|---|
| Domain | An invoice can only be posted from an allowed state. | An entity method checks the transition. The aggregate groups the parts that must remain consistent. A domain event records the fact that posting occurred. |
| Application service layer | Load the invoice, check access, invoke posting and save. | A Feature answers one use case. An ApplicationService coordinates Features. An Interaction is the live context of a client-driven process: its state, shared by the clients that operate it, kept between calls in memory or a store; it calls Features or writes through what it holds. |
| Outbound adapter | Translate partner rate formats and failures into the application's vocabulary. | Register the adapter as a dependency. A protocol can express the interface the Feature and its test double share. |
| Infrastructure and composition | Supply a database, map tables, configure transport and wire dependencies. | The composition root chooses providers. Database constraints may enforce an invariant across writers; the domain gives that invariant its business meaning. |

A useful placement test is to replace HTTP with a queue, then replace the external provider
with a fake. The invoice transition should still have the same meaning. A Feature is atomic
in the sense of **one application intent**. Its decorator does not open a transaction.
The [repository unit of work](persistence/transactions.md#join-and-commit) supplies that guarantee.

### Registration, runtime and built-in operations

In the [runnable catalog service](../entrypoints/first-service.md), the DTO names the request,
the Feature implements it and the bus decorator registers their association. The REST
decorator describes a binding. At runtime the bus dispatches the DTO; the gateway handles
the wire. The programming model combines declarative registration with ordinary Python
classes and methods. Domain rules can be exercised directly and the complete use case
can be exercised through its bus.

For standard reads, compose typed DTOs with `EntityReads[T]` for supported operations
such as lookup and search. For writes, `EntityEdits[T]` and `EntityImports[T]` supply
reusable edit and import flows. The host selects the operations and enforces access and
business rules. Posting an invoice with accounting consequences deserves a named command.
[Record operations](../application_components/records.md)

### Place contexts, processes and data independently

A modular monolith runs several bounded contexts as one deployed application. A microservice
deployment moves an owner behind a process and network boundary. Either design still
needs explicit data ownership. Here A through E denote different business contexts.

| Data placement | Why choose it | Consequence for a use case |
|---|---|---|
| A through E share one database | Operate one store and coordinate related local writes. | Repositories using the same Sincpro Database object may join the same active unit. A shared server address alone establishes no shared transaction. |
| Each context owns a database | Deploy, migrate or recover each owner's data independently. | A's commit cannot roll back B's commit. Define how a caller recovers partial progress. |
| A, B and C share one database; D and E share another | Keep selected local invariants together while separating other workloads. | A and B can join a compatible local unit. A change spanning C and D crosses a commit boundary even when both run in one process. |

Use the [remote bus](../entrypoints/remote-contexts.md) when a caller needs an answer from a
remotely hosted operation. Use [event-driven delivery](../application_components/events.md)
when consumers react to a fact on their own schedule. A remote call can lose its response
after commit. A published fact can arrive twice. Design the retry at the boundary where
the business effect occurs.

### Choose the storage model

An ORM maps domain objects and relations to relational tables. In the SQLAlchemy adapter,
`template_table.entity_table` constructs a table definition with framework conventions,
and `map_aggregates` associates types and tables. The deployment applies schema changes
through migrations. A **mixin** adds an opt-in capability to a Python type. For example,
`AuditedMixin` supplies actor fields, while the mapping needs audit columns and the
database configuration supplies the actor. `ArchivableMixin` supports retiring a record
while keeping it available by identity. [Mapping walkthrough](persistence/guide.md) ·
[Entity mixins](../../sincpro_framework/ddd/entity/mixins/)

Storage models answer different questions. A relational database can enforce constraints
and commit related rows. A key–value store can hold scoped working state with an expiry.
Object storage holds bytes addressed by an object key. An event stream represents ordered
facts and can itself be persisted in a relational table. Choose the model based on the
reads, writes and failure behavior the use case needs. [Context stores](context.md#store-selection) ·
[Object storage](../application_components/object-storage.md)

### Storing events, rebuilding state and publishing messages

A row-backed invoice can record domain events while its current fields remain the source
for the next read. With `EventSourcedMixin`, the stream is authoritative: the repository
rebuilds the entity by applying its events in order and saves changes by appending new
events. Two writers starting from the same version compete for the next stream version.
The losing writer must reload before making another decision. Publishing selected events to
another service is a separate responsibility under either storage model.
[Event-sourced implementation](../../sincpro_framework/ddd/entity/mixins/event_sourced.py) ·
[Publication and recovery](../application_components/events.md#record-and-publish)

## Executable example

One module stands in for the files of two contexts, so it runs as written; each block is the
file it would be. `common` is the foundational context; `payments` reaches it through its bus.

```python
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from sincpro_framework import ApplicationService, DataTransferObject, Feature, BoundedContext
from sincpro_framework.ddd import DomainError
from sincpro_framework.test_environment.unit import override_dependencies

# domains/common — its bus is its only door
class CommandResolveCustomer(DataTransferObject):
    customer_id: str


class ResponseResolveCustomer(DataTransferObject):
    customer_id: str
    credit_limit: Decimal


common = BoundedContext("common")


@common.feature(CommandResolveCustomer)
class ResolveCustomer(Feature):
    def execute(self, dto: CommandResolveCustomer) -> ResponseResolveCustomer:
        return ResponseResolveCustomer(customer_id=dto.customer_id, credit_limit=Decimal("500"))
```

The domain of `payments`: the rule lives on the type it constrains, and the port the use cases
call is declared here because two implementations exist, the processor and a test double.

```python
# domains/payments/domain/charge.py
class CreditLimitExceeded(DomainError):
    pass


@dataclass(frozen=True)
class Charge:
    amount: Decimal
    credit_limit: Decimal

    def check_limit(self) -> None:
        if self.amount > self.credit_limit:
            raise CreditLimitExceeded(f"{self.amount} exceeds the limit {self.credit_limit}")


class CardProcessor(Protocol):  # a port: the use cases call it, two adapters implement it
    def charge(self, token: str, amount: Decimal) -> str: ...
```

The adapter is how a charge gets done, and `infrastructure/` is the only place that chooses it.

```python
# domains/payments/adapters/cybersource.py
class CyberSourceProcessor:
    def charge(self, token: str, amount: Decimal) -> str:
        return f"cs-{token}-{amount}"


# domains/payments/infrastructure/dependencies.py and framework.py
class PaymentsDependencyContextType:
    processor: CardProcessor
    common: BoundedContext


payments = BoundedContext[PaymentsDependencyContextType]("payments")
payments.add_dependency("processor", CyberSourceProcessor())
payments.add_dependency("common", common)  # a lower context, reached through its bus


class PaymentsFeature(Feature, PaymentsDependencyContextType):
    pass


class PaymentsApplicationService(ApplicationService, PaymentsDependencyContextType):
    pass
```

One file per use case. The ApplicationService asks `common` through its bus, checks the rule on
the domain type, and composes a Feature of its own bus.

```python
# domains/payments/services/tokenize_card.py and pay_with_card.py
class CommandTokenizeCard(DataTransferObject):
    card_number: str


class ResponseTokenizeCard(DataTransferObject):
    token: str


@payments.feature(CommandTokenizeCard)
class TokenizeCard(PaymentsFeature):
    def execute(self, dto: CommandTokenizeCard) -> ResponseTokenizeCard:
        return ResponseTokenizeCard(token=f"tok{dto.card_number[-4:]}")


class CommandPayWithCard(DataTransferObject):
    customer_id: str
    card_number: str
    amount: Decimal


class ResponsePayWithCard(DataTransferObject):
    transaction_id: str


@payments.app_service(CommandPayWithCard)
class PayWithCard(PaymentsApplicationService):
    def execute(self, dto: CommandPayWithCard) -> ResponsePayWithCard:
        customer = self.common(CommandResolveCustomer(customer_id=dto.customer_id), ResponseResolveCustomer)
        Charge(amount=dto.amount, credit_limit=customer.credit_limit).check_limit()
        card = self.feature_bus(CommandTokenizeCard(card_number=dto.card_number), ResponseTokenizeCard)
        return ResponsePayWithCard(transaction_id=self.processor.charge(card.token, dto.amount))
```

Every caller executes the same DTO on the bus. The rule refuses with a `DomainError`, whichever
caller asked, and a test replaces the adapter without touching a use case.

```python
paid = payments(
    CommandPayWithCard(customer_id="C-1", card_number="4111111111111111", amount=Decimal("120")),
    ResponsePayWithCard,
)
assert paid.transaction_id == "cs-tok1111-120"

try:
    payments(
        CommandPayWithCard(customer_id="C-1", card_number="4111111111111111", amount=Decimal("900")),
        ResponsePayWithCard,
    )
except CreditLimitExceeded:
    refused = True
assert refused


class FakeProcessor:
    def charge(self, token: str, amount: Decimal) -> str:
        return "fake"


with override_dependencies(payments, processor=FakeProcessor()):
    paid = payments(
        CommandPayWithCard(customer_id="C-1", card_number="4111111111111111", amount=Decimal("10")),
        ResponsePayWithCard,
    )
assert paid.transaction_id == "fake"
```

The logs of that call share one `correlation_id` across `payments` and `common`: the
[execution context](context.md) follows the work across contexts.

## Reference

| Name | Import | What it does |
|---|---|---|
| `BoundedContext` | `sincpro_framework` | One bounded context: registers handlers by DTO, holds dependencies, executes `billing(dto, Response)` |
| `Feature`, `ApplicationService` | `sincpro_framework` | One use case; a composition of Features through `self.feature_bus` |
| `DataTransferObject` | `sincpro_framework` | Everything that crosses the bus: Commands, Queries, Responses |
| `add_dependency(name, instance)` | on `BoundedContext` | `self.<name>` in a handler, `billing.deps.<name>` outside; a name registered twice raises |
| `DomainError` | `sincpro_framework.ddd` | An expected refusal of the business; every wire maps its kind ([failures](failures.md)) |
| `layer_violations(package, ignore=())` | `sincpro_framework.test_environment.unit` | The import rules below, read from the source without importing it |
| `import_cycles(package)` | `sincpro_framework.test_environment.unit` | Modules that import each other while loading |
| `unregistered_dependencies(billing)` | `sincpro_framework.test_environment.unit` | Every declared dependency nobody registered, per handler |
| `override_dependencies(billing, **adapters)` | `sincpro_framework.test_environment.unit` | Replaces named adapters for a block, in tests |

The rules `layer_violations` checks:

| Rule | What it says |
|---|---|
| `domain-is-vocabulary` | Within a context, `domain/` imports only `domain/` |
| `adapters-are-independent` | Files inside one folder under `adapters/` may import each other; a different adapter module is not imported |
| `services-reused-through-bus` | No handler class and no function is imported from a service module; its DTO goes on the bus |
| `entrypoints-are-outermost` | Only `entrypoints/` imports `entrypoints/` |
| `contexts-are-acyclic` | Two contexts never depend on each other |
| `common-imports-no-context` | A context named `common` imports no sibling context |

They are conventions, not a cage: a project passes the ones it does not follow in `ignore`.

## What it does not do

- **It does not decide your bounded contexts.** The extraction test and the `common/` questions
  guide the decision; the model is the team's.
- **It does not generate the layout.** The layers are conventions checked by `layer_violations`,
  not folders the framework creates.
- **It does not put a transaction around a use case.** A Feature is one application intent; the
  [unit of work](persistence/transactions.md) decides what commits together.
- **It does not make a cross-context call atomic.** Contexts on different databases or services
  commit separately; design recovery at the boundary (see above).

[Bus](../../sincpro_framework/bounded_context.py) · [Layer checks](../../sincpro_framework/test_environment/unit/analysis/architecture.py) · [Example test](../../tests/docs/test_persistence_guide.py)
