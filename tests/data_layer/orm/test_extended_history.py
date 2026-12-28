"""What an order that tells its changes says once it is given to a module that extends it: what it
recorded before, and one change with what moved before and after — the same in every store."""

from dataclasses import dataclass

import pytest
from sqlalchemy import Column, ForeignKey, MetaData, Table, Text
from sqlalchemy.orm import registry

from sincpro_framework.data_layer.orm import Repository, map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import (
    entity_table,
)
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import ChangeTrackingMixin, DomainEvent, Entity

from .engines import ENGINES, fresh


@dataclass(kw_only=True)
class OrderConfirmed(DomainEvent):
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
