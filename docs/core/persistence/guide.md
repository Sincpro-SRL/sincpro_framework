# Build a billing repository

The sequence builds customers and invoices, maps relations, exercises repository writes and reads, records facts and checks aggregate extension. Run the Python blocks in order. The same billing model continues throughout the sequence.

Install `sincpro-framework[sqlalchemy]` to run the mapped examples. The guide creates a
local SQLite file. Run it in a scratch directory. Use a supported database and verify its
constraints and isolation for production, and read [transactions](transactions.md) before
moving any effect to another service or provider.

| Task | Entry point in the guide |
|---|---|
| Create a model and persist a record | [Mapping](#map-the-aggregates-and-open-a-repository) |
| Call a repository from an operation | [Feature composition](#inject-persistence-into-a-feature) |
| Save related work atomically | [Unit of work](#commit-related-writes-as-a-unit) |
| Support a paginated read | [Criteria and pagination](#filter-order-count-and-continue-a-query) |
| Separate event recording and delivery | [Recording](#record-what-an-invoice-did), [publication](#hand-off-facts-after-a-successful-commit) |
| Add storage owned by a separate module | [Extension](#install-a-separately-owned-extension) |

The headings are convenient entry points when looking up an operation. To run the sample
as a single program, execute the blocks in order so the shared model and data are available.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### Model customers and invoices

Keep invoice posting on the invoice. A customer can expose related invoices for reading without owning their writes. The relationship ownership is made explicit in the next step.

```python
from dataclasses import dataclass, field

from sincpro_framework.ddd import ArchivableMixin, Entity, EntityCollection


@dataclass
class Customer(ArchivableMixin, Entity):
    name: str = ""
    email: str = ""
    invoices: list["Invoice"] = field(default_factory=list)   # one2many, read off the FK


@dataclass
class Invoice(Entity):
    number: str = ""
    customer_id: str = ""
    total: int = 0
    state: str = "draft"
    customer: Customer | None = None                           # many2one, same FK

    def post(self) -> None:
        self.state = "posted"
        self.record(InvoicePosted(invoice_id=self.id, total=self.total))


class Customers(EntityCollection[Customer]): ...


class Invoices(EntityCollection[Invoice]): ...
```

### Map the aggregates and open a repository

The SQL mapping adds a unique invoice number and a foreign key to the customer. The relation is marked `owned=False` because each invoice is its own aggregate. The local SQLite file makes the examples runnable. A deployment creates and evolves its schema using [migrations](migrations.md).

```python
from sqlalchemy import Column, ForeignKey, Integer, Text
from sqlalchemy.orm import registry

from sincpro_framework.data_layer.orm import Database, TableRelation, Repository, map_aggregates, template_table

billing = registry()
customer_table = template_table.entity_table(
    "customer",
    billing.metadata,
    Column("name", Text, nullable=False),
    Column("email", Text),
    *template_table.archive_columns(),
)
invoice_table = template_table.entity_table(
    "invoice",
    billing.metadata,
    Column("number", Text, nullable=False, unique=True),
    Column("customer_id", Text, ForeignKey("customer.id"), nullable=False),
    Column("total", Integer, nullable=False),
    Column("state", Text, nullable=False),
)
map_aggregates(
    billing,
    {Customer: customer_table, Invoice: invoice_table},
    # An invoice is an aggregate of its own: the customer reads them, never writes or removes them.
    relations={Customer: {"invoices": TableRelation.foreign_key(Invoice, identified_by="customer_id", owned=False)}},
)

database = Database("sqlite:///billing.sqlite3")
billing.metadata.create_all(database.engine)      # a real project runs its migrations instead
repository = Repository(database)
```

```python
from decimal import Decimal

from pydantic import BaseModel

from sincpro_framework.data_layer.orm import TypedJson


class Address(BaseModel):
    city: str
    street: str = ""


@dataclass
class Parcel:
    product: str
    weight: Decimal


@dataclass
class Shipping(Entity):
    address: Address | None = None
    parcels: list[Parcel] = field(default_factory=list)


depot = registry()
shipping_table = template_table.entity_table(
    "shipping",
    depot.metadata,
    Column("address", TypedJson(Address)),                    # None is NULL
    Column("parcels", TypedJson(list[Parcel]), nullable=False),
)
map_aggregates(depot, {Shipping: shipping_table})
shippings = Repository(Database("sqlite://"))
depot.metadata.create_all(shippings.database.engine)

sent = Shipping(address=Address(city="La Paz"), parcels=[Parcel("P-1", Decimal("2.5"))])
shippings.save(sent)

shipping = shippings.get(Shipping, sent.id)
assert shipping is not None and shipping.address is not None
shipping.address.city = "Sucre"                               # changed inside, never assigned
shipping.parcels.append(Parcel("P-2", Decimal("1")))
shippings.save(shipping)

again = shippings.get(Shipping, sent.id)
assert again is not None and again.address == Address(city="Sucre")
assert again.parcels[1].weight == Decimal("1")                # the type, never a dict
```

### Inject persistence into a Feature

Composition registers the repository. The Feature chooses which aggregate operation to perform, while the DTO remains independent of SQLAlchemy. This registration is also the place to exchange the adapter for tests.

```python
from sincpro_framework import DataTransferObject, Feature, BoundedContext

billing_bus = BoundedContext("billing", log_after_execution=False)
billing_bus.add_dependency("repository", repository)


class CommandRegisterCustomer(DataTransferObject):
    name: str
    email: str


class ResponseRegisterCustomer(DataTransferObject):
    customer_id: str


@billing_bus.feature(CommandRegisterCustomer)
class RegisterCustomer(Feature):
    repository: Repository

    def execute(self, dto: CommandRegisterCustomer) -> ResponseRegisterCustomer:
        customer = Customer(name=dto.name, email=dto.email)
        self.repository.save(customer)
        return ResponseRegisterCustomer(customer_id=customer.id)


registered = billing_bus(
    CommandRegisterCustomer(name="Ana", email="ana@acme.bo"), ResponseRegisterCustomer
)
ana = repository.get(Customer, registered.customer_id)
assert ana.name == "Ana"
```

### Create, update and remove records

Use the repository methods according to the intended lifecycle. A record that must remain addressable for references can be archived. Verify [archive selection](access.md#archive-selection) before making archived records visible in a list.

```python
luis = Customer(name="Luis", email="luis@acme.bo")
repository.save(luis)
assert luis.version == 1

repository.save([
    Invoice(number="F-001", customer_id=ana.id, total=100),
    Invoice(number="F-002", customer_id=ana.id, total=250),
    Invoice(number="F-003", customer_id=luis.id, total=40),
])

first = repository.get_by(Invoice, number="F-001")
first.state = "posted"
repository.save(first)                     # an update: version 1 → 2
assert repository.get(Invoice, first.id).state == "posted"
```

```python
from sincpro_framework.ddd import exceptions

mine = repository.get(Invoice, first.id)
theirs = repository.get(Invoice, first.id)
mine.total = 110
repository.save(mine)

theirs.total = 999
try:
    repository.save(theirs)
    raise AssertionError("the stale write should have been refused")
except exceptions.StaleAggregate:
    pass
```

```python
from sincpro_framework.ddd import Condition, Criteria, Operator

temporary = Customer(name="Temporal")
repository.save(temporary)
repository.remove(temporary)
assert repository.get(Customer, temporary.id) is None

repository.archive(luis)
assert luis.id not in [customer.id for customer in repository.search(Customers).items]

archived = Criteria(
    selection=Condition(field="archived_at", operator=Operator.IS_NULL, value=False)
)
assert [customer.name for customer in repository.search(Customers, archived).items] == ["Luis"]
```

### Commit related writes as a unit

Operations inside the repository context participate in its transaction. A save can flush work before the surrounding unit commits. Use the [transaction contract](transactions.md#join-and-commit) when the unit includes several calls through the bus.

```python
with repository.context() as unit:
    posted = unit.get_by(Invoice, number="F-002")
    posted.state = "posted"
    unit.save(posted)
    unit.save(Invoice(number="F-004", customer_id=ana.id, total=75))

try:
    with repository.context() as unit:
        unit.save(Invoice(number="F-005", customer_id=ana.id, total=10))
        raise RuntimeError("the payment gateway is down")
except RuntimeError:
    pass
assert repository.get_by(Invoice, number="F-005") is None     # rolled back
```

### Filter, order, count and continue a query

Build the question with [Criteria](criteria.md). When continuing a page, preserve the query, caller scope and ordering, and use the returned cursor. Check which count a read requests when it is also paginated.

```python
assert repository.exists(Invoice, Criteria(selection=Condition(field="number", value="F-001")))
assert repository.get_by(Invoice, number="F-404") is None
assert repository.count(Invoice).value == 4
assert sorted(repository.pluck(Invoice, "number")) == ["F-001", "F-002", "F-003", "F-004"]
assert sorted(repository.distinct(Invoice, "state")) == ["draft", "posted"]
```

```python
big_ones = Criteria.model_validate({
    "selection": {"field": "total", "operator": ">=", "value": 75},
    "order": [{"field": "total", "descending": True}],
    "pagination": {"limit": 2},
})
page = repository.search(Invoices, big_ones)

assert [invoice.number for invoice in page.items] == ["F-002", "F-001"]
assert page.count.value == 3
assert page.cursor is not None                      # there is a next page
```

```python
from sincpro_framework.ddd import Cursor, Pagination

next_page = repository.search(
    Invoices,
    big_ones.model_copy(
        update={"pagination": Pagination(limit=2, strategy=Cursor(token=page.cursor))}
    ),
)
assert [invoice.number for invoice in next_page.items] == ["F-004"]
```

```python
anas_drafts = Criteria.model_validate({
    "selection": {"all": [
        {"field": "customer_id", "value": ana.id},
        {"field": "state", "value": "draft"},
    ]},
})
assert [invoice.number for invoice in repository.search(Invoices, anas_drafts).items] == [
    "F-004"
]
```

```python
every_invoice = repository.fetch_all(Invoices)      # every page, as one collection
assert len(every_invoice.items) == 4

assert repository.measures(Invoice, None, total=("sum", "total")) == {"total": 475}
```

```python
anas_books = repository.narrowed(Criteria(selection=Condition(field="customer_id", value=ana.id)))
assert anas_books.count(Invoice).value == 3
```

```python
from sincpro_framework.ddd import EntityCollection
from sincpro_framework.data_layer.orm import DatabaseAggregateRepository


class InvoiceBook(DatabaseAggregateRepository[Invoice]):
    """Billing's questions about invoices, by their names."""

    def drafts_of(self, customer: Customer) -> EntityCollection[Invoice]:
        return self.search(Criteria.model_validate({
            "selection": {"all": [
                {"field": "customer_id", "value": customer.id},
                {"field": "state", "value": "draft"},
            ]},
        }))


book = InvoiceBook(repository)
assert [invoice.number for invoice in book.drafts_of(ana).items] == ["F-004"]
assert book.measures(total=("sum", "total")) == {"total": 475}

with book.context() as unit:                  # the same class, bound to one transaction
    assert [invoice.number for invoice in unit.drafts_of(ana).items] == ["F-004"]
```

### Load the related state the caller needs

Specify the relation paths needed for this read. A loaded relation is evidence of what was requested, while the ownership configured in the mapping determines how repository writes can affect that relation.

```python
with_customer = Criteria.model_validate({
    "order": [{"field": "number"}],
    "specification": {"number": {}, "customer": {"specification": {"name": {}}}},
})
invoices = repository.search(Invoices, with_customer).items
assert invoices[0].customer.name == "Ana"

customers_with_invoices = Criteria.model_validate({
    "selection": {"field": "name", "value": "Ana"},
    "specification": {
        "invoices": {"order": [{"field": "number"}], "pagination": {"limit": 2}},
    },
})
[customer] = repository.search(Customers, customers_with_invoices).items
assert [invoice.number for invoice in customer.invoices] == ["F-001", "F-002"]
```

### Apply write policies through repository hooks

The hook participates in the repository path. Exercise all operations that should run the policy and keep record invariants on the model when they apply outside that path.

```python
from sincpro_framework.ddd import Hook, Hooks, exceptions


class Numbering:
    def __init__(self) -> None:
        self.last = 100

    def next(self) -> str:
        self.last += 1
        return f"F-{self.last}"


invoicing_hooks = Hooks(None)


@invoicing_hooks.on(Invoice)
class TotalIsPositive(Hook):
    def before_save(self, invoice: Invoice) -> None:
        if invoice.total <= 0:
            raise exceptions.DomainError(f"invoice {invoice.number} has no total")


@invoicing_hooks.on(Invoice, after=TotalIsPositive)
class NumberNewInvoices(Hook):
    numbering: Numbering

    def before_create(self, invoice: Invoice) -> None:
        if not invoice.number:
            invoice.number = self.numbering.next()


accounting = BoundedContext("accounting", log_after_execution=False)
accounting.add_dependency("numbering", Numbering())
invoicing_hooks.inject(accounting)
numbered = Repository(database, invoicing_hooks)

fresh = Invoice(customer_id=ana.id, total=30)
numbered.save(fresh)
assert fresh.number == "F-101"
try:
    numbered.save(Invoice(number="F-006", customer_id=ana.id, total=0))
    raise AssertionError("the hook should have refused it")
except exceptions.DomainError:
    pass
```

### Record what an invoice did

Record business facts where the domain decides they occurred. The repository configuration determines how those facts are written and published. Recording a fact and notifying a downstream system are separate steps.

```python
from sincpro_framework.ddd import DomainEvent


@dataclass(kw_only=True)
class BillingEvent(DomainEvent):
    name = "billing.v1.event"


@dataclass(kw_only=True)
class InvoicePosted(BillingEvent):
    name = "billing.invoice.v1.posted"     # the wire name; never change it
    invoice_id: str = ""
    total: int = 0
```

```python
from sincpro_framework.event_driven import Publisher, Subscriber
from sincpro_framework.event_driven.adapters.sync_queue import SyncQueue

notifications = BoundedContext("notifications", log_after_execution=False)
sent: list[str] = []


@notifications.feature(InvoicePosted)
class EmailTheCustomer(Feature):
    def execute(self, dto: InvoicePosted) -> None:
        sent.append(dto.invoice_id)


publisher = Publisher(SyncQueue(Subscriber(notifications)))

draft = repository.get_by(Invoice, number="F-004")
draft.post()
repository.save(draft)
for event in draft.pull_events():          # pulling hands them back and forgets them
    publisher.publish(event)

assert sent == [draft.id]
```

### Trace changes beside current records

This example keeps current state in mapped records and records changes as separate facts. Reads of current state can still come from the repository. Use the [event specification](../../application_components/events.md) to choose how to deliver these changes.

```python
from typing import ClassVar

from sincpro_framework.ddd import ChangeTrackingMixin, EntityDeleted, EntityUpdated


@dataclass(kw_only=True)
class PaymentUpdated(EntityUpdated, BillingEvent):
    name = "billing.payment.v1.updated"


@dataclass(kw_only=True)
class PaymentDeleted(EntityDeleted, BillingEvent):
    name = "billing.payment.v1.deleted"


@dataclass
class Payment(ChangeTrackingMixin, Entity):
    change_event: ClassVar[type[DomainEvent]] = PaymentUpdated
    delete_event: ClassVar[type[DomainEvent]] = PaymentDeleted
    amount: int = 0
    method: str = "cash"
    receipt_cache: str = field(default="", metadata={"tracked": False})


payment_table = template_table.entity_table(
    "payment",
    billing.metadata,
    Column("amount", Integer),
    Column("method", Text),
    Column("receipt_cache", Text),
)
map_aggregates(billing, {Payment: payment_table})
billing.metadata.create_all(database.engine)

payment = Payment(amount=100)
repository.save(payment)

payment = repository.get(Payment, payment.id)
payment.amount = 120
payment.method = "qr"
payment.receipt_cache = "<html>…</html>"      # not tracked
repository.save(payment)

[updated] = payment.pull_events()
assert isinstance(updated, EntityUpdated)
assert updated.changes == {"amount": (100, 120), "method": ("cash", "qr")}
```

```python
from sincpro_framework.ddd.criteria import Node, Sort
from sincpro_framework.data_layer.orm import map_events, template_table

billing_events = template_table.event_table("billing_events", billing.metadata)
map_events(billing, BillingEvent, billing_events)       # BillingEvent and every subclass
billing.metadata.create_all(database.engine)

payment = repository.get(Payment, payment.id)
payment.amount = 130
repository.save(payment)                    # the payment, and its PaymentUpdated, one commit

about_the_payment = Criteria(
    selection=Condition(field="entity_id", value=payment.id), order=Sort.parse("id")
)
[stored] = repository.fetch_all(PaymentUpdated, about_the_payment).items   # its history
assert stored.changes == {"amount": (120, 130)}
assert [type(one) for one in repository.fetch_all(BillingEvent, about_the_payment).items] == [
    PaymentUpdated
]
```

```python
repository.remove(repository.get(Payment, payment.id))

assert repository.get(Payment, payment.id) is None
assert [type(one) for one in repository.fetch_all(BillingEvent, about_the_payment).items] == [
    PaymentUpdated,
    PaymentDeleted,
]
```

### Reconstruct an aggregate from facts

This example changes the persistence model: the event stream supplies the facts used to reconstruct state. Plan the lifetime of event schemas and the recovery of any derived state before using this approach in production.

```python
from sincpro_framework.ddd import EventSourcedMixin


@dataclass(kw_only=True)
class MoneyDeposited(BillingEvent):
    name = "billing.account.v1.money_deposited"
    amount: int = 0


@dataclass(kw_only=True)
class MoneyWithdrawn(BillingEvent):
    name = "billing.account.v1.money_withdrawn"
    amount: int = 0


@dataclass
class CustomerAccount(EventSourcedMixin, Entity):
    event_base = BillingEvent                      # where its events are read from
    balance: int = 0

    def deposit(self, amount: int) -> None:
        self.happened(MoneyDeposited(amount=amount))

    def withdraw(self, amount: int) -> None:
        if amount > self.balance:
            raise exceptions.DomainError("not enough money in the account")
        self.happened(MoneyWithdrawn(amount=amount))

    def apply(self, event: DomainEvent) -> None:   # how each event moves the state
        match event:
            case MoneyDeposited():
                self.balance += event.amount
            case MoneyWithdrawn():
                self.balance -= event.amount


account = CustomerAccount(id="acc-1")
account.deposit(500)
account.deposit(300)
repository.save(account)                           # two events; no row for the account

account = repository.get(CustomerAccount, "acc-1")  # rebuilt from them, in order
account.withdraw(200)
repository.save(account)

again = repository.get(CustomerAccount, "acc-1")
assert (again.balance, again.version) == (600, 3)
```

```python
mine = repository.get(CustomerAccount, "acc-1")
theirs = repository.get(CustomerAccount, "acc-1")
mine.deposit(10)
repository.save(mine)
theirs.withdraw(10)
try:
    repository.save(theirs)
    raise AssertionError("the second writer must rebuild first")
except exceptions.StaleAggregate:
    pass
```

### Hand off facts after a successful commit

Publish only after the repository accepts the transaction. Define how a persisted event is found again after a process interruption and how a consumer handles a repeated delivery.

```python
from sincpro_framework.ddd import DeliverableEventMixin


@dataclass(kw_only=True)
class InvoiceSent(DeliverableEventMixin, BillingEvent):    # heard beyond the context
    name = "billing.invoice.v1.sent"                        # a contract: explicit, versioned
    invoice_id: str = ""


shipping = BoundedContext("shipping", log_after_execution=False)
shipped: list[str] = []


@shipping.feature(InvoiceSent)
class ShipTheInvoice(Feature):
    def execute(self, dto: InvoiceSent) -> None:
        shipped.append(dto.invoice_id)


to_shipping = Publisher(SyncQueue(Subscriber(shipping)))   # or FastStreamQueue(kafka)
delivering = Repository(database, publish_on_commit=to_shipping)

with delivering.context() as unit:
    invoice = unit.get_by(Invoice, number="F-003")
    invoice.state = "sent"
    invoice.record(InvoiceSent(invoice_id=invoice.id))
    unit.save(invoice)                                 # the invoice and its event, one commit
    assert shipped == []                               # nothing goes out before the commit

assert shipped == [invoice.id]                         # once it committed
assert invoice.pull_events() == []                     # taken: never handed on twice

[sent] = delivering.fetch_all(InvoiceSent).items
assert sent.delivered_at is not None and sent.delivery_attempts == 1
assert "delivered_at" not in sent.as_json()            # its delivery is never sent with it
```

```python
never_sent = Criteria(selection=Condition(field="delivered_at", operator=Operator.IS_NULL, value=True))
assert delivering.count(InvoiceSent, never_sent).value == 0
```

```python
from sincpro_framework.ddd.repositories import PublishOnCommit

invoices_only = Repository(
    database, publish_on_commit=PublishOnCommit(to_shipping, entities=[Invoice])
)


class InvoiceEvents(PublishOnCommit):
    def publishes(self, event: DomainEvent) -> bool:        # what goes out
        return isinstance(event, InvoiceSent)

    def publisher_of(self, event: DomainEvent) -> Publisher:  # and to which publisher
        return to_shipping


measured = Repository(database, publish_on_commit=InvoiceEvents(to_shipping))
```

### Test the use case through its repository port

The memory adapter makes a focused test easy to run. Use an engine-specific test for mapping, transaction isolation, constraints and query behavior.

```python
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.test_environment.unit import override_dependencies


def test_registering_a_customer_stores_it():
    in_memory = MemoryRepository()

    with override_dependencies(billing_bus, repository=in_memory):
        answer = billing_bus(
            CommandRegisterCustomer(name="Eva", email="eva@acme.bo"), ResponseRegisterCustomer
        )

    assert in_memory.get(Customer, answer.customer_id).name == "Eva"


test_registering_a_customer_stores_it()
```

### Install a separately owned extension

The extending module receives the core mapping and registers the fields it owns. Check the published model when modules can be installed independently.

```python
from sqlalchemy import Table

credit = registry()
credit_invoice_table = template_table.entity_table(
    "credit_note",
    credit.metadata,
    Column("number", Text, nullable=False),
    Column("total", Integer, nullable=False),
)


@dataclass
class Note(Entity):
    number: str = ""
    total: int = 0


@dataclass
class CreditNote(Note):
    reason: str = ""


credit_reason_table = Table(
    "credit_note_reason",
    credit.metadata,
    Column("id", Text, ForeignKey("credit_note.id"), primary_key=True),
    Column("reason", Text, nullable=False),
)
map_aggregates(credit, {Note: credit_invoice_table, CreditNote: credit_reason_table})
credit.metadata.create_all(database.engine)

note = CreditNote(number="NC-1", total=50, reason="returned goods")
repository.save(note)
stored = repository.get(CreditNote, note.id)
assert (stored.number, stored.total, stored.reason) == ("NC-1", 50, "returned goods")
```

### Keep a working draft and activate it

The saved working values have a draft revision. The business record has its own version. A caller that submits an old draft must still pass the current data scope and aggregate invariants.

```python
from decimal import Decimal

from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework import BoundedContext
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Edit,
    EditAction,
    EntityEdits,
    Get,
    ResponseEdit,
    ResponsePaginatedQuery,
    ResponseRecord,
    Search,
    compute,
)


@dataclass
class Quote(Entity):
    customer: str = ""
    amount: Decimal = Decimal("0")
    discount: Decimal = Decimal("0")
    total: Decimal = Decimal("0")

    @compute(lambda q: q.total, depends=lambda q: [q.amount, q.discount])
    def total_of(self) -> Decimal:
        return self.amount - self.discount


class ResponseQuote(ResponseRecord):
    quote: Quote


class ResponseEditQuote(ResponseEdit):
    quote: Quote


class ResponseQuotes(ResponsePaginatedQuery):
    quotes: list[Quote]


class QueryGetQuote(Get[Quote, ResponseQuote]):
    pass


class QueryListQuotes(Search[Quote, ResponseQuotes]):
    pass


class CommandEditQuote(Edit[Quote, ResponseEditQuote]):
    pass


quotes_bus = BoundedContext("quotes", log_after_execution=False)
quotes = MemoryRepository()
quotes_bus.add_dependency("repository", quotes)
quotes_bus.store_context_in(InMemoryContexts())          # a KeyValueContexts over Redis in production


@quotes_bus.feature([QueryGetQuote, QueryListQuotes, CommandEditQuote])
class QuoteForms(EntityEdits[Quote]):
    pass


with quotes_bus.context({"tenant_id": "acme", "user_id": "ana"}):
    drafted = quotes_bus(
        CommandEditQuote(id="0192q1", values={"customer": "Eva", "amount": "100", "discount": "5"}),
        ResponseEditQuote,
    )
    assert drafted.quote.total == Decimal("95") and quotes.get(Quote, "0192q1") is None

    # the browser closed: the draft is found again, where it was left
    again = quotes_bus(QueryGetQuote(id="0192q1", draft=True), ResponseQuote)
    assert again.draft.version == drafted.draft.version
    mine = quotes_bus(QueryListQuotes(drafts=True), ResponseQuotes)
    assert [one.id for one in mine.quotes] == ["0192q1"]

    saved = quotes_bus(
        CommandEditQuote(id="0192q1", version=again.draft.version, action=EditAction.SAVE),
        ResponseEditQuote,
    )
    assert saved.draft is None and quotes.get(Quote, "0192q1").total == Decimal("95")
```
