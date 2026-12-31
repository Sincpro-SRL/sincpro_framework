"""What an order that tells its changes says once it is given to a module that extends it: what it
recorded before, and one change with what moved before and after — the same in every store. And
its history, one whatever class it was read as when each event was recorded."""

from dataclasses import dataclass

import pytest
from sqlalchemy import Column, ForeignKey, MetaData, Table, Text
from sqlalchemy.orm import registry

from sincpro_framework import BoundedContext
from sincpro_framework.data_layer.orm import Repository, map_aggregates, map_events
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import (
    entity_table,
    event_table,
)
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    ChangeTrackingMixin,
    DomainEvent,
    DomainEvents,
    Entity,
    EntityReads,
    ResponsePaginatedQuery,
    history_of,
)

from .engines import ENGINES, fresh


@dataclass(kw_only=True)
class SalesEvent(DomainEvent):
    name = "tests.told.sales.v1.event"


@dataclass(kw_only=True)
class OrderConfirmed(SalesEvent):
    name = "tests.told.order.v1.confirmed"
    number: str = ""


@dataclass
class Order(ChangeTrackingMixin, Entity):
    number: str = ""
    state: str = "draft"

    def confirm(self) -> None:
        self.state = "confirmed"
        self.record(OrderConfirmed(number=self.number))


@dataclass
class OrderDelivery(Order):
    route: str | None = None


class ResponseSalesEvents(ResponsePaginatedQuery):
    events: list[SalesEvent]


class QueryOrderEvents(DomainEvents[Order, ResponseSalesEvents]):
    pass


class QueryDeliveryEvents(DomainEvents[OrderDelivery, ResponseSalesEvents]):
    pass


metadata = MetaData()
mapping = registry(metadata=metadata)
map_aggregates(
    mapping,
    {
        Order: entity_table(
            "told_order", metadata, Column("number", Text), Column("state", Text)
        )
    },
)
map_aggregates(
    mapping,
    {
        OrderDelivery: Table(
            "told_delivery",
            metadata,
            Column("id", Text, ForeignKey("told_order.id"), primary_key=True),
            Column("route", Text),
        )
    },
)
map_events(mapping, SalesEvent, event_table("told_events", metadata))


@pytest.fixture(params=["memory", *ENGINES])
def store(request):
    """A store holding order "1", a draft of no module."""
    if request.param == "memory":
        store = MemoryRepository().extended(Order, OrderDelivery)
    else:
        store = Repository(fresh(request.param, metadata))
    store.save(Order(id="1", number="N1"))
    return store


def told(order: Order) -> list[tuple[str, dict | None]]:
    return [
        (type(one).__name__, getattr(one, "changes", None)) for one in order.recorded_events()
    ]


def test_one_change_tells_what_moved_before_and_after_the_extension(store):
    """The order is confirmed, then given to the delivery module, then saved once."""
    with store.context() as unit:
        order = unit.get(Order, "1")
        order.confirm()
        delivery = unit.extend(order, OrderDelivery)
        delivery.route = "north"
        unit.save(delivery)

    confirmed, updated = told(delivery)
    assert confirmed == ("OrderConfirmed", None)
    assert updated == (
        "EntityUpdated",
        {"state": ("draft", "confirmed"), "route": (None, "north")},
    )


def test_extending_tells_nothing_by_itself(store):
    delivery = store.extend(store.get(Order, "1"), OrderDelivery)
    assert told(delivery) == []

    store.save(delivery)
    assert told(delivery) == []


def test_the_history_is_one_whatever_class_the_order_was_read_as(store):
    """The order is confirmed, given to the delivery module, and confirmed again."""
    sales = BoundedContext("sales", log_after_execution=False)
    sales.add_dependency("repository", store)
    sales.feature(QueryOrderEvents)(EntityReads[Order])
    sales.feature(QueryDeliveryEvents)(EntityReads[OrderDelivery])
    order = store.get(Order, "1")
    order.confirm()
    store.save(order)
    delivery = store.extend(store.get(Order, "1"), OrderDelivery)
    delivery.confirm()
    store.save(delivery)

    asked_of_the_order = sales(QueryOrderEvents(id="1"), ResponseSalesEvents).events
    asked_of_the_delivery = sales(QueryDeliveryEvents(id="1"), ResponseSalesEvents).events
    read_with_the_record = store.search(SalesEvent, history_of(store.get(Order, "1"))).items

    assert [one.entity_type for one in asked_of_the_order] == ["Order", "OrderDelivery"]
    assert asked_of_the_delivery == asked_of_the_order
    assert sorted(one.id for one in read_with_the_record) == [
        one.id for one in asked_of_the_order
    ]
