"""Publishing on commit: what an aggregate recorded goes to a publisher once the write committed —
never before, never after a rollback, once — and the stored event says whether it went out."""

import threading
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import timedelta

import pytest
from structlog.testing import capture_logs

from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import DeliverableEventMixin, DomainEvent, Entity
from sincpro_framework.ddd.entity import utc_now
from sincpro_framework.ddd.repositories import PublishOnCommit


@dataclass(kw_only=True)
class ShopEvent(DomainEvent):
    name = "tests.commit.v1.event"


@dataclass(kw_only=True)
class OrderShipped(DeliverableEventMixin, ShopEvent):
    name = "tests.commit.order.v1.shipped"


@dataclass(kw_only=True)
class StockCounted(ShopEvent):
    name = "tests.commit.v1.stock_counted"


@dataclass
class Order(Entity):
    def ship(self) -> None:
        self.record(OrderShipped())
        self.record(StockCounted())


@dataclass
class Shelf(Entity):
    def ship(self) -> None:
        self.record(OrderShipped())


@dataclass
class ColdShelf(Shelf):
    """A shelf of the module that adds refrigeration."""

    degrees: int = 4


class Broker:
    def __init__(self) -> None:
        self.sent: list[DomainEvent] = []
        self.down = False

    def publish(self, event: DomainEvent) -> None:
        if self.down:
            raise ConnectionError("the broker is down")
        self.sent.append(event)


def shipped(repository: MemoryRepository, order: Order) -> OrderShipped:
    """The stored row of the order's shipment, as the event table holds it."""
    [stored] = repository.fetch_all(OrderShipped).items
    assert stored.entity_id == order.id
    return stored


def test_inside_a_unit_of_work_it_goes_out_after_the_commit_and_never_after_a_rollback():
    broker = Broker()
    repository = MemoryRepository(publish_on_commit=broker)

    with repository.context() as unit:
        order = Order()
        order.ship()
        unit.save(order)
        assert broker.sent == []
    assert [type(one) for one in broker.sent] == [OrderShipped]

    with pytest.raises(RuntimeError), repository.context() as unit:
        undone = Order()
        undone.ship()
        unit.save(undone)
        raise RuntimeError("undone")
    assert len(broker.sent) == 1


def test_only_deliverable_events_go_out_and_the_rest_stay_with_the_aggregate():
    broker = Broker()
    repository = MemoryRepository(publish_on_commit=broker)
    order = Order()
    order.ship()

    repository.save(order)

    assert [type(one) for one in broker.sent] == [OrderShipped]
    assert [type(one) for one in order.pull_events()] == [StockCounted]


def test_saving_the_aggregate_again_never_publishes_twice():
    broker = Broker()
    repository = MemoryRepository(publish_on_commit=broker)
    order = Order()
    order.ship()

    repository.save(order)
    repository.save(order)

    assert len(broker.sent) == 1


def test_the_stored_event_says_when_it_went_out_and_how_many_attempts_it_took():
    repository = MemoryRepository(publish_on_commit=Broker())
    order = Order()
    order.ship()

    repository.save(order)

    stored = shipped(repository, order)
    assert stored.delivered_at is not None
    assert stored.delivery_attempts == 1


def test_the_stored_event_says_why_it_did_not_go_out():
    broker = Broker()
    broker.down = True
    repository = MemoryRepository(publish_on_commit=broker)
    order = Order()
    order.ship()

    repository.save(order)

    stored = shipped(repository, order)
    assert stored.delivered_at is None
    assert "the broker is down" in stored.delivery["last_error"]


def test_a_forwarded_event_is_stamped_once_the_forwarding_delivered_it():
    class Forwarded:
        attempts = 3

        def __init__(self) -> None:
            self.delivered_at = utc_now()
            self.last_error = None

    class LaterBroker:
        def __init__(self) -> None:
            self.pending: list[Future] = []

        def publish(self, event: DomainEvent) -> Future:
            later: Future = Future()
            self.pending.append(later)
            return later

    broker = LaterBroker()
    repository = MemoryRepository(publish_on_commit=broker)
    order = Order()
    order.ship()
    repository.save(order)
    assert shipped(repository, order).delivered_at is None

    broker.pending[0].set_result(Forwarded())

    stored = shipped(repository, order)
    assert stored.delivered_at is not None
    assert stored.delivery_attempts == 3


def test_entities_and_when_narrow_what_goes_out():
    broker = Broker()
    repository = MemoryRepository(
        publish_on_commit=PublishOnCommit(
            broker, entities=[Shelf], when=lambda event: not event.label
        )
    )
    order, shelf, labelled = Order(), Shelf(), Shelf()
    order.ship()
    shelf.ship()
    labelled.record(OrderShipped(label={"es": "oculto"}))

    repository.save([order, shelf, labelled])

    assert [one.entity_id for one in broker.sent] == [shelf.id]


def test_an_entity_named_is_published_as_what_a_module_extends_it_into_too():
    every_shelf, cold_shelves = Broker(), Broker()

    for broker, entity in ((every_shelf, Shelf), (cold_shelves, ColdShelf)):
        repository = MemoryRepository(
            publish_on_commit=PublishOnCommit(broker, entities=[entity])
        ).extended(Shelf, ColdShelf)
        shelf, cold = Shelf(), ColdShelf()
        shelf.ship()
        cold.ship()
        repository.save([shelf, cold])

    assert [one.entity_type for one in every_shelf.sent] == ["Shelf", "ColdShelf"]
    assert [one.entity_type for one in cold_shelves.sent] == ["ColdShelf"]


def test_a_subclass_picks_a_publisher_per_event_and_what_goes_out():
    rabbit, audit = Broker(), Broker()

    class ShopEvents(PublishOnCommit):
        def publishes(self, event: DomainEvent) -> bool:
            return isinstance(event, ShopEvent)

        def publisher_of(self, event: DomainEvent) -> Broker:
            return rabbit if isinstance(event, OrderShipped) else audit

    repository = MemoryRepository(publish_on_commit=ShopEvents(rabbit))
    order = Order()
    order.ship()

    repository.save(order)

    assert [type(one) for one in rabbit.sent] == [OrderShipped]
    assert [type(one) for one in audit.sent] == [StockCounted]


# Handed again: redeliver


class Forwarded:
    """What a forwarding reports once it delivered."""

    attempts = 1

    def __init__(self) -> None:
        self.delivered_at = utc_now()
        self.last_error = None


class Refusing(Broker):
    """A broker that refuses some events for good — a poison message."""

    def __init__(self, refused: set[str]) -> None:
        super().__init__()
        self.refused = refused

    def publish(self, event: DomainEvent) -> None:
        if event.entity_id in self.refused:
            raise ValueError(f"{event.entity_id} is refused by every consumer")
        self.sent.append(event)


def _stored_long_ago(repository: MemoryRepository, *entities: str) -> None:
    """Rows a process left undelivered two hours ago, never tried."""
    long_ago = utc_now() - timedelta(hours=2)
    repository.add(
        *(OrderShipped(entity_id=entity, created_at=long_ago) for entity in entities)
    )


def test_redeliver_waits_older_than_before_handing_the_same_row_again():
    broker = Broker()
    broker.down = True
    publishing = PublishOnCommit(broker)
    repository = MemoryRepository(publish_on_commit=publishing)
    _stored_long_ago(repository, "o-1")

    assert publishing.redeliver(repository, OrderShipped, older_than=timedelta(hours=1)) == 1
    assert publishing.redeliver(repository, OrderShipped, older_than=timedelta(hours=1)) == 0

    broker.down = False
    assert publishing.redeliver(repository, OrderShipped, older_than=timedelta(0)) == 1
    [stored] = repository.fetch_all(OrderShipped).items
    assert stored.delivered_at is not None and stored.delivery_attempts == 2
    assert [one.entity_id for one in broker.sent] == ["o-1"]


def test_redeliver_never_hands_on_again_a_row_whose_forwarding_is_still_on_its_way():
    pending: list[Future] = []

    class LaterBroker:
        def publish(self, event: DomainEvent) -> Future:
            later: Future = Future()
            pending.append(later)
            return later

    publishing = PublishOnCommit(LaterBroker())
    repository = MemoryRepository(publish_on_commit=publishing)
    _stored_long_ago(repository, "o-1")

    assert publishing.redeliver(repository, OrderShipped, older_than=timedelta(hours=1)) == 1
    assert publishing.redeliver(repository, OrderShipped, older_than=timedelta(hours=1)) == 0
    pending[0].set_result(Forwarded())

    [stored] = repository.fetch_all(OrderShipped).items
    assert stored.delivered_at is not None and len(pending) == 1


def test_a_row_tried_max_attempts_times_is_parked_and_never_holds_back_the_rest():
    broker = Refusing({"o-1"})
    publishing = PublishOnCommit(broker)
    repository = MemoryRepository(publish_on_commit=publishing)
    _stored_long_ago(repository, "o-1", "o-2", "o-3")

    with capture_logs() as logs:
        for _ in range(3):
            publishing.redeliver(
                repository, OrderShipped, older_than=timedelta(0), limit=1, max_attempts=1
            )

    assert [one.entity_id for one in broker.sent] == ["o-2", "o-3"]
    assert any("passed over" in one["event"] for one in logs)


def test_without_max_attempts_a_refused_row_is_tried_on_every_walk():
    broker = Refusing({"o-1"})
    publishing = PublishOnCommit(broker)
    repository = MemoryRepository(publish_on_commit=publishing)
    _stored_long_ago(repository, "o-1")

    for _ in range(3):
        publishing.redeliver(repository, OrderShipped, older_than=timedelta(0))

    [stored] = repository.fetch_all(OrderShipped).items
    assert stored.delivered_at is None and stored.delivery_attempts == 3


def test_a_row_another_replica_claimed_is_passed_over():
    """Two replicas walking at once: the rows one holds, the other never hands on."""
    broker = Broker()
    publishing = PublishOnCommit(broker)
    repository = MemoryRepository(publish_on_commit=publishing)
    _stored_long_ago(repository, "o-1")
    claimed, walked = threading.Event(), threading.Event()
    handed: list[int] = []

    def other_replica() -> None:
        try:
            assert claimed.wait(5)
            handed.append(
                publishing.redeliver(repository, OrderShipped, older_than=timedelta(0))
            )
        finally:
            walked.set()

    replica = threading.Thread(target=other_replica)
    replica.start()
    with repository.context() as unit:
        unit.search(OrderShipped, for_update=True)
        claimed.set()
        assert walked.wait(5)
    replica.join(5)

    assert handed == [0] and broker.sent == []
