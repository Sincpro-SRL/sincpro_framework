"""The orders a form edits in `test_forms_with_relations.py`: lines with taxes of their own, and the
records of other aggregates their keys name.

    Order ── lines ── taxes       parts: a list a form sends is every one there is
      │        └──── product      another aggregate's record, named by a key
      ├──── customer
      └──── labels                many-to-many: named by id
    Parcel ── items               its reading names no relation, and no rule reads one
      └──── carrier
"""

from dataclasses import dataclass, field

from sqlalchemy import Column, ForeignKey, Integer, MetaData, Table, Text
from sqlalchemy.orm import registry

from sincpro_framework import BoundedContext
from sincpro_framework.context.adapters.stores import InMemoryContexts
from sincpro_framework.data_layer.orm import (
    Orphans,
    Repository,
    TableRelation,
    map_aggregates,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Edit,
    Entity,
    EntityCollection,
    EntityEdits,
    EntityImports,
    Get,
    Import,
    PreviewEntity,
    ResponseEdit,
    ResponseImport,
    ResponsePaginatedQuery,
    ResponsePreviewEntity,
    ResponseRecord,
    Search,
    Specification,
    check,
    compute,
    exceptions,
)


@dataclass(kw_only=True)
class Customer(Entity):
    name: str = ""
    region: str = ""
    credit: int = 1000
    days: int = 0


@dataclass(kw_only=True)
class Product(Entity):
    name: str = ""
    price: int = 0


@dataclass(kw_only=True)
class Label(Entity):
    name: str = ""


@dataclass(kw_only=True)
class Tax(Entity):
    line_id: str | None = None
    rate: int = 0


@dataclass(kw_only=True)
class Line(Entity):
    order_id: str | None = None
    product_id: str | None = None
    product: Product | None = None
    quantity: int = 1
    cost: int = 0
    amount: int = 0
    rates: int = 0
    taxes: list[Tax] = field(default_factory=list)

    @compute(lambda line: line.amount, depends=lambda line: (line.product, line.quantity))
    def amount_of(self) -> int:
        return self.quantity * self.product.price if self.product is not None else 0

    @compute(lambda line: line.rates, depends=lambda line: (line.taxes,))
    def rates_of(self) -> int:
        return sum(tax.rate for tax in self.taxes)


@dataclass(kw_only=True)
class Order(Entity):
    number: str = ""
    customer_id: str | None = None
    customer: Customer | None = None
    lines: list[Line] = field(default_factory=list)
    labels: list[Label] = field(default_factory=list)
    total: int = 0
    days: int = 0

    @compute(lambda order: order.days, depends=lambda order: (order.customer,), editable=True)
    def days_of(self) -> int:
        return self.customer.days if self.customer is not None else 0

    @compute(lambda order: order.total, depends=lambda order: (order.lines,))
    def total_of(self) -> int:
        return sum(line.amount for line in self.lines)

    @check(lambda order: (order.total, order.customer))
    def within_the_credit(self) -> None:
        if self.customer is not None and self.total > self.customer.credit:
            raise exceptions.InvalidValue(
                f"{self.customer.name} buys up to {self.customer.credit}", ("total",)
            )

    @classmethod
    def DEFAULT_READING(cls) -> Specification:
        return Specification.model_validate(
            {
                "customer": {"specification": {"name": {}}},
                "labels": {},
                "lines": {"specification": {"product_id": {}, "quantity": {}, "taxes": {}}},
            }
        )


@dataclass(kw_only=True)
class Carrier(Entity):
    name: str = ""


@dataclass(kw_only=True)
class Item(Entity):
    parcel_id: str | None = None
    name: str = ""


@dataclass(kw_only=True)
class Parcel(Entity):
    number: str = ""
    carrier_id: str | None = None
    carrier: Carrier | None = None
    items: EntityCollection[Item] = field(default_factory=EntityCollection)


metadata = MetaData()
map_aggregates(
    registry(metadata=metadata),
    {
        Customer: entity_table(
            "form_customer",
            metadata,
            Column("name", Text),
            Column("region", Text),
            Column("credit", Integer),
            Column("days", Integer),
        ),
        Product: entity_table(
            "form_product", metadata, Column("name", Text), Column("price", Integer)
        ),
        Label: entity_table("form_label", metadata, Column("name", Text)),
        Order: entity_table(
            "form_order",
            metadata,
            Column("number", Text),
            Column("customer_id", Text, ForeignKey("form_customer.id")),
            Column("total", Integer),
            Column("days", Integer),
        ),
        Line: entity_table(
            "form_line",
            metadata,
            Column("order_id", Text, ForeignKey("form_order.id")),
            Column("product_id", Text, ForeignKey("form_product.id")),
            Column("quantity", Integer),
            Column("cost", Integer),
            Column("amount", Integer),
            Column("rates", Integer),
        ),
        Tax: entity_table(
            "form_tax",
            metadata,
            Column("line_id", Text, ForeignKey("form_line.id")),
            Column("rate", Integer),
        ),
        Carrier: entity_table("form_carrier", metadata, Column("name", Text)),
        Parcel: entity_table(
            "form_parcel",
            metadata,
            Column("number", Text),
            Column("carrier_id", Text, ForeignKey("form_carrier.id")),
        ),
        Item: entity_table(
            "form_item",
            metadata,
            Column("parcel_id", Text, ForeignKey("form_parcel.id")),
            Column("name", Text),
        ),
    },
    relations={
        Order: {
            "customer": TableRelation.foreign_key(Customer, "customer_id"),
            "lines": TableRelation.foreign_key(Line, "order_id", orphans=Orphans.DELETE),
            "labels": TableRelation.many_to_many(
                Label,
                through=Table(
                    "form_order_label",
                    metadata,
                    Column("order_id", Text, ForeignKey("form_order.id"), primary_key=True),
                    Column("label_id", Text, ForeignKey("form_label.id"), primary_key=True),
                ),
                this_key="order_id",
                related_key="label_id",
            ),
        },
        Line: {
            "product": TableRelation.foreign_key(Product, "product_id"),
            "taxes": TableRelation.foreign_key(Tax, "line_id", orphans=Orphans.DELETE),
        },
        Parcel: {
            "carrier": TableRelation.foreign_key(Carrier, "carrier_id"),
            "items": TableRelation.foreign_key(Item, "parcel_id", orphans=Orphans.DELETE),
        },
    },
)


class ResponseOrder(ResponseRecord):
    order: Order


class ResponseEditOrder(ResponseEdit):
    order: Order


class ResponseOrders(ResponsePaginatedQuery):
    orders: list[Order]


class QueryGetOrder(Get[Order, ResponseOrder]):
    pass


class QueryListOrders(Search[Order, ResponseOrders]):
    pass


class QueryPreviewOrder(PreviewEntity[Order, ResponsePreviewEntity]):
    pass


class CommandEditOrder(Edit[Order, ResponseEditOrder]):
    pass


class CommandImportOrders(Import[Order, ResponseImport]):
    pass


class ResponseParcel(ResponseRecord):
    parcel: Parcel


class ResponseEditParcel(ResponseEdit):
    parcel: Parcel


class ResponseParcels(ResponsePaginatedQuery):
    parcels: list[Parcel]


class QueryGetParcel(Get[Parcel, ResponseParcel]):
    pass


class QueryListParcels(Search[Parcel, ResponseParcels]):
    pass


class CommandEditParcel(Edit[Parcel, ResponseEditParcel]):
    pass


type Store = MemoryRepository | Repository


def sales_desk(store: Store) -> BoundedContext:
    """The forms of orders and parcels over `store`, their drafts in memory."""
    desk = BoundedContext("sales_desk", log_after_execution=False)
    desk.add_dependency("repository", store)
    desk.store_context_in(InMemoryContexts())

    @desk.feature([QueryGetOrder, QueryListOrders, QueryPreviewOrder, CommandEditOrder])
    class OrderForms(EntityEdits[Order]):
        pass

    @desk.feature(CommandImportOrders)
    class OrderImports(EntityImports[Order]):
        pass

    @desk.feature([QueryGetParcel, QueryListParcels, CommandEditParcel])
    class ParcelForms(EntityEdits[Parcel]):
        pass

    return desk


def with_an_order(store: Store) -> Store:
    """Order `o1` of Ana, labelled `urgent`: one desk with two taxes and two lamps with none. Parcel
    `p1`, carried by Fast, with a book and a pen."""
    ana = Customer(id="ana", name="Ana", region="north", days=30)
    poor = Customer(id="poor", name="Poor", region="south", credit=100, days=5)
    store.save([ana, poor])
    desk, lamp = Product(id="desk", name="Desk", price=50), Product(id="lamp", price=5)
    store.save([desk, lamp])
    urgent = Label(id="urgent", name="Urgent")
    store.save([urgent, Label(id="gift", name="Gift")])
    taxes = [Tax(id="t1", line_id="l1", rate=13), Tax(id="t2", line_id="l1", rate=3)]
    lines = [
        Line(id="l1", order_id="o1", product_id="desk", product=desk, cost=7, taxes=taxes),
        Line(id="l2", order_id="o1", product_id="lamp", product=lamp, quantity=2),
    ]
    store.save(
        Order(
            id="o1",
            number="N1",
            customer_id="ana",
            customer=ana,
            lines=lines,
            labels=[urgent],
        )
    )
    fast = Carrier(id="fast", name="Fast")
    store.save(fast)
    items = [Item(id=name, parcel_id="p1", name=name) for name in ("book", "pen")]
    store.save(
        Parcel(
            id="p1",
            number="P1",
            carrier_id="fast",
            carrier=fast,
            items=EntityCollection.whole(items),
        )
    )
    return store


def stored_order(store: Store, order_id: str = "o1") -> Order:
    """The order stored under `order_id`: the test fails when there is none."""
    order = store.get(Order, order_id)
    assert order is not None
    return order


def stored_lines(
    store: Store, order_id: str = "o1"
) -> dict[str, tuple[str, int, int, list[int]]]:
    """Each line stored of an order, by its id: its product, its quantity, its amount and the rates
    of its taxes."""
    with store.context() as repository:
        order = repository.get(Order, order_id)
        assert order is not None
        return {
            line.id: (
                line.product_id or "",
                line.quantity,
                line.amount,
                sorted(tax.rate for tax in line.taxes),
            )
            for line in order.lines
        }


def stored_items(store: Store) -> list[str]:
    """The names of the items stored of parcel `p1`."""
    with store.context() as repository:
        parcel = repository.get(Parcel, "p1")
        assert parcel is not None
        return sorted(item.name for item in parcel.items)
