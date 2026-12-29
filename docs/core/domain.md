# Domain model

The domain owns the rules that stay true however an operation is invoked: over HTTP, from an
MCP tool, from a queue or from a test. In billing, "an invoice never exceeds the customer's
credit limit" and "only a draft invoice is posted" belong to the model. The Feature decides which
records to load and coordinates the work, the repository commits the result, and a gateway
serializes it. None of them repeats the rule.

## The problem: the same rule, written four times

A billing service starts with one REST endpoint that checks the credit limit before saving. Then
an import job saves invoices without the check. Then an MCP tool lets an assistant add lines, and
its author copies the check, but compares the subtotal and ignores the discount. Months later the
four copies disagree, and a customer is over the limit through the one path nobody updated.

The rule was never the endpoint's. It belongs to the invoice, and every path that writes an invoice
has to meet it without knowing it exists.

## The engineering concept

This is the **Domain Model** pattern ([Fowler, PoEAA](https://martinfowler.com/eaaCatalog/domainModel.html))
in the vocabulary of **Domain-Driven Design** (Eric Evans, *Domain-Driven Design*, 2003):

| Building block | What it is | In billing |
|---|---|---|
| **Entity** | An object with an identity that survives its changes | An invoice keeps its id while its lines change |
| **Value Object** | A value defined by what it holds, validated when built | A quantity above zero, an amount in a currency |
| **Aggregate** | The cluster of entities kept consistent by one transaction, entered through its root | The invoice and its lines: the credit limit spans all of them |
| **Domain Event** | A fact that already happened, named in the past tense | `billing.v1.invoice_posted` |
| **Invariant** | A rule the aggregate holds after every operation | Total ≤ credit limit |

Vaughn Vernon's [Effective Aggregate Design](https://www.dddcommunity.org/library/vernon_2011/)
adds the rules this framework follows: protect true invariants inside the aggregate boundary,
keep aggregates small, and reference other aggregates by identity.

## How the industry solves it, and the alternatives

| Approach | Where the rule lives | Trade-off |
|---|---|---|
| Transaction Script (Django views, Flask handlers, most Odoo methods) | In each operation | Simple at first; every new path copies or forgets the rule |
| Active Record (Django models, Rails, Odoo `@api.constrains`) | On the persisted model, mixed with SQL access | Close to the data, but the model drags the database into every test |
| Anemic model + service layer (Spring services over JPA entities) | In services; entities are data bags | Rules spread across services that share entities |
| Rich domain model (DDD, Axon, Python's `dataclasses` + repositories) | On the entity, persisted by a separate mapper | Rules are tested without a database; needs a mapper |

## How Sincpro does it, and why

An entity is a plain `@dataclass` that extends `Entity`. It carries four fields every aggregate
needs (`id`, `created_at`, `updated_at`, `version`) and nothing from the database: SQLAlchemy
mapping is declared apart, in the persistence layer (Fowler's
[Data Mapper](https://martinfowler.com/eaaCatalog/dataMapper.html)). Rules are declared on the
methods that hold them, so they run in the same place whichever path writes:

- **`@check(watches)`** declares a rule over the fields it reads. A **save runs every check**
  and refuses the whole write with `ChecksFailed`. A form being edited runs only the checks the
  change reaches and answers a `FormWarning`, so a client is warned before it submits. The rule is
  written once and judged in both places.
- **`@compute(field, depends)`** derives a field from others. A save and a preview compute it the
  same way, so the total a user sees while editing is the total stored.
- **A save reads nothing to run them.** A rule over a relation the record does not hold whole, or
  over the customer `customer_id` named before it was given anew, is left out: the computed field
  retains its value, and the log says which rule and how to read what it needs. Assign the
  customer beside its key, or save through an `Edit`, which reads it.
- **`ValueObject(primitive, name=, holds=)`** builds a validated primitive that stays the
  primitive (an `int` that is a `Quantity`), so stores and JSON see a plain value. Its `holds`
  rule is published in the schema, so a client validates it offline too.
- **Domain methods** (`post()`) hold state transitions and raise `DomainError` when the business
  refuses. A `DomainError` is a refusal, not a fault: observability does not count it as an error.
- **A rule that reads another aggregate is not a check.** It needs the bus, so it is a hook
  (`before_save`) or the Feature's job. This keeps the aggregate testable on its own.
- **`version`** is raised by the adapter on every write; a save carrying an older version is
  refused as `StaleAggregate` (optimistic concurrency, see
  [transactions](persistence/transactions.md)).

Why declared on methods instead of validators in the API layer: the framework exposes the same
operation over REST, JSON-RPC, gRPC, MCP and queues. A rule in any one of those layers would be
missing from the others.

<a id="entity-and-aggregate"></a>

## The aggregate on one page

```mermaid
flowchart LR
    Wire["REST · MCP · queue · test"] --> Feature["Feature: load, call domain methods"]
    Feature --> Root["Invoice (aggregate root)"]
    Root --> Lines["InvoiceLine × n (owned)"]
    Feature --> Repo["repository.save(invoice)"]
    Repo --> Compute["@compute: total"]
    Compute --> Checks["@check: every rule, lines first"]
    Checks -->|"all hold"| Commit["write + version + 1"]
    Checks -->|"one breaks"| Refuse["ChecksFailed, nothing written"]
```

## Executable example

An invoice whose total is computed from its lines and must stay within the credit limit. It runs
on the in-memory repository, the same contract the SQL adapter meets.

```python
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum

from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    DomainEvent,
    Entity,
    EntityCollection,
    ValueObject,
    check,
    compute,
    exceptions,
)

Quantity = ValueObject(int, name="Quantity", holds=lambda v: v > 0)


class InvoiceState(StrEnum):
    DRAFT = "draft"
    POSTED = "posted"


@dataclass
class InvoiceLine(Entity):
    product: str = ""
    quantity: Quantity = Quantity(1)
    price: Decimal = Decimal("0")


@dataclass
class Invoice(Entity):
    customer: str = ""
    state: InvoiceState = InvoiceState.DRAFT
    credit_limit: Decimal = Decimal("100")
    lines: EntityCollection[InvoiceLine] = field(default_factory=EntityCollection)
    total: Decimal = Decimal("0")

    @compute(lambda i: i.total, depends=lambda i: i.lines)
    def summed(self) -> Decimal:
        return sum((line.quantity * line.price for line in self.lines), Decimal("0"))

    @check(lambda i: [i.total, i.credit_limit])
    def within_credit(self) -> None:
        if self.total > self.credit_limit:
            raise exceptions.InvalidValue(f"{self.total} is over the credit limit")

    def post(self) -> None:
        if self.state != InvoiceState.DRAFT:
            raise exceptions.DomainError("only a draft invoice is posted")
        self.state = InvoiceState.POSTED


@dataclass(kw_only=True)
class InvoicePosted(DomainEvent):
    name = "billing.v1.invoice_posted"
    invoice_id: str
```

A save computes the total, then runs every check. The second save breaks the limit and nothing is
written; the stored version stays 1.

```python
invoices = MemoryRepository()
invoice = Invoice(
    customer="ACME",
    lines=[InvoiceLine(product="Coffee", quantity=Quantity(2), price=Decimal("30"))],
)
with invoices.context():
    invoices.save(invoice)
assert invoice.total == Decimal("60")

invoice.lines = invoice.lines.append(
    InvoiceLine(product="Tea", quantity=Quantity(3), price=Decimal("20"))
)
try:
    with invoices.context():
        invoices.save(invoice)
    raise AssertionError("an invoice over its credit limit was saved")
except exceptions.ChecksFailed as refused:
    assert "over the credit limit" in str(refused)
assert invoices.get(Invoice, invoice.id).version == 1
```

A value object refuses a bad value when it is built, and a domain method refuses an invalid
transition:

```python
try:
    Quantity(0)
    raise AssertionError("a zero quantity was built")
except ValueError as refused:
    assert "v > 0" in str(refused)

draft = Invoice(customer="Globex")
draft.post()
try:
    draft.post()
    raise AssertionError("an invoice was posted twice")
except exceptions.DomainError:
    pass
assert draft.state == InvoiceState.POSTED
```

## Facts and state

A domain event describes a fact that already occurred. Recording it on an entity supports audit
and downstream work while the entity's current state stays in its mapped tables; a model using
event sourcing (`EventSourcedMixin`) rebuilds its state from the stream of facts instead. Each
bounded context stores its events in one table. Choose per aggregate; see
[events and delivery](../application_components/events.md).

Values whose meaning depends on more than a number have their own types: [Money](money.md) for
amounts in a currency, [tenant-scoped values](by-tenant.md) for values that vary with the tenant.

<a id="metamodel"></a>

## Metamodel and published vocabulary

The runtime metamodel combines the model's declarations (fields, relations, checks, computations,
`ValueObject` rules) with what the repository adapter can answer. It describes identity,
properties, relations and query capabilities, and gateways publish it so a client builds forms and
filters from the same vocabulary. A client can validate the published subset offline; the server
still runs every check, permission and transactional rule. Follow a model across the boundary in
the [contract export](../entrypoints/contracts.md).

What a store knows of a class is asked of the store that keeps it, when the contract is written:
SQLAlchemy answers for every class it maps, and a class no store keeps is published as its
annotations say. A store of the project's own answers for its classes the same way:

```python
from dataclasses import dataclass

from sincpro_framework.ddd import Entity
from sincpro_framework.ddd.metamodel import StoreFacts, contract_of, register_facts_source


@dataclass
class Account(Entity):
    code: str = ""


register_facts_source(
    lambda entity: StoreFacts(identity="code") if entity is Account else None
)

assert contract_of(Account)["x-sincpro"]["identity"] == "code"
```

## Reference

| Name | Kind | What it does |
|---|---|---|
| `Entity` | dataclass base | `id` (UUIDv7 text), `created_at`, `updated_at`, `version`; class methods `DEFAULT_GET_ID`, `DEFAULT_READING`, `DEFAULT_ORDER`, `DEFAULT_DISPLAY`, `DEFAULT_LITERAL_SEARCH` say how it is read |
| `EntityCollection[T]` | immutable collection | Owned records; `append`, and every change, answers a new collection |
| `@check(watches)` | decorator | A rule over fields; raises `InvalidValue` when broken; every save runs it |
| `@compute(field, depends=None, editable=False)` | decorator | Derives `field`; a save and a preview compute it the same way |
| `ValueObject(type, validate_fn=None, name=, holds=)` | factory | A validated primitive; `holds` is published to clients |
| `DomainEvent` | dataclass base | A fact; `name` is its wire identity (`context.vN.fact`) |
| `exceptions.DomainError` | error | A business refusal; not a fault |
| `exceptions.InvalidValue` / `ChecksFailed` | error | A broken rule; a save raises `ChecksFailed` with every failure |
| `exceptions.StaleAggregate` | error | A save carrying an older `version` than the stored row |
| `violations_of(repository, Entity, Entity.rule)` | function | Rows stored before a rule existed that break it |
| `contract_of(Entity)` (`ddd.metamodel`) | function | What a client is published of the entity: JSON Schema with `x-sincpro` |
| `register_facts_source(source)` (`ddd.metamodel`) | function | A store of the project's own, asked what it knows of the classes it keeps; the last one registered is asked first |

## What it does not do

- A check never reads another aggregate or calls the bus; use a `before_save` hook or the Feature.
- The domain never imports an ORM, a gateway or a broker; `sincpro_framework.ddd` has no
  database dependency.
- A rule a database must answer over millions of rows belongs in a `computed(sql=…, python=…)`
  field that the check reads; a check runs in Python on the records being saved.
- Client-side validation from the metamodel is a convenience; the server's checks are the
  authority.

[Entity](../../sincpro_framework/ddd/entity/entity.py) ·
[Checks](../../sincpro_framework/ddd/entity/checks.py) ·
[Computations](../../sincpro_framework/ddd/entity/computations.py) ·
[Value objects](../../sincpro_framework/ddd/value_object.py) ·
[Metamodel](../../sincpro_framework/ddd/metamodel/) · [Entity tests](../../tests/ddd/)
