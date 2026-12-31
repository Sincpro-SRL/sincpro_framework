"""A subscriber is the buses it was given, and executes the ones whose registry knows the
event — a Feature here, an ApplicationService there, nothing on the bus that said nothing."""

import asyncio
from dataclasses import dataclass

from sincpro_framework import BoundedContext, Feature
from sincpro_framework.ddd.events import DomainEvent
from sincpro_framework.event_driven import (
    Subscriber,
)

from .models import (
    CommandAudit,
    NobodyListens,
    ResponseAudit,
    ResponseNotify,
    Ticket,
    TicketClosed,
)


def test_an_entity_records_and_the_feature_pulls():
    ticket = Ticket(title="printer")
    ticket.close("fixed")

    recorded = ticket.pull_events()

    assert [one.name for one in recorded] == ["TicketClosed"]
    assert recorded[0].entity_id == ticket.id and recorded[0].entity_type == "Ticket"
    assert ticket.pull_events() == [], "pulled once, gone: nothing here stores an event"


def test_several_framework_instances_each_obey_the_event_their_decorator_names(
    subscriber, feature_bus, app_service_bus, heard
):
    """Three `BoundedContext` instances. The event reaches the Feature and the ApplicationService
    that named it in their decorator, in the order the buses were given, and the silent one
    hears nothing. The command reaches only the bus that registered it."""
    answers = subscriber.handle(TicketClosed(reason="fixed"))

    assert answers == [ResponseNotify(sent="fixed"), ResponseAudit(logged="audited fixed")]
    assert heard == {"support": ["fixed"], "audit": ["audited fixed"]}
    assert subscriber.listeners("TicketClosed") == [feature_bus, app_service_bus]
    assert subscriber.listeners("audit.CommandAudit") == [app_service_bus]
    assert subscriber.listeners("NobodyListens") == []
    assert (
        app_service_bus(CommandAudit(text="by command"), ResponseAudit).logged == "by command"
    )


def test_an_event_nobody_knows_answers_nothing(subscriber):
    assert subscriber.handle(NobodyListens()) == []
    assert subscriber.event_type("TicketClosed") is TicketClosed
    assert subscriber.event_type("NobodyListens") is None


def test_the_async_subscriber_runs_each_bus_through_its_async_facade(subscriber, heard):
    answers = asyncio.run(
        subscriber.get_async_subscriber().handle(TicketClosed(reason="direct"))
    )

    assert answers == [ResponseNotify(sent="direct"), ResponseAudit(logged="audited direct")]
    assert heard == {"support": ["direct"], "audit": ["audited direct"]}


def test_a_subscriber_may_be_empty():
    empty = Subscriber()

    assert empty.handle(TicketClosed(reason="x")) == []
    assert empty.listeners("TicketClosed") == []


# --- the two identities of an event, and which one travels ---------------------------------


def _declaring(wire: str, suffix: str) -> type:
    """A context's own class for a wire name — what a context that may not import the
    publisher's module writes for itself."""

    @dataclass(kw_only=True)
    class Restated(DomainEvent):
        name = wire
        reason: str = ""

    Restated.__name__ = f"Restated_{suffix}"
    return Restated


def _listening(name: str, declared: type, into: list[str]) -> BoundedContext:
    bus = BoundedContext(name, log_after_execution=False)

    @bus.feature(declared)
    class Reacts(Feature):
        def execute(self, dto) -> ResponseNotify:
            into.append(f"{name}:{type(dto).__name__}")
            return ResponseNotify(sent="ok")

    return bus


def test_each_bus_is_handed_the_class_it_declared_for_that_wire_name():
    """An event has two identities and only one of them travels: the wire name crosses a
    process and a bounded context, the Python class cannot. A context that may not import the
    publisher's module declares its own class under the same name.

    The bus is chosen by name and then dispatches by class, so handing it the publisher's
    instance used to ask it for a class it never registered — `UnknownDTOToExecute`, and in a
    background worker that refusal is one log line in another process.
    """
    wire = "execution.v1.run_advanced"
    seen: list[str] = []
    first = _listening("catalog", _declaring(wire, "catalog"), seen)
    second = _listening("project", _declaring(wire, "project"), seen)

    published = _declaring(wire, "execution")(reason="fitted")
    answers = Subscriber(first, second).handle(published)

    assert seen == ["catalog:Restated_catalog", "project:Restated_project"]
    assert len(answers) == 2


def test_the_async_subscriber_hands_each_bus_its_own_class_too():
    """The same two identities through the async facade — the path a broker consumer takes."""
    wire = "execution.v1.run_advanced"
    seen: list[str] = []
    first = _listening("catalog", _declaring(wire, "catalog"), seen)
    second = _listening("project", _declaring(wire, "project"), seen)

    published = _declaring(wire, "execution")(reason="fitted")
    asyncio.run(Subscriber(first, second).get_async_subscriber().handle(published))

    assert seen == ["catalog:Restated_catalog", "project:Restated_project"]


def test_a_class_the_bus_itself_declared_is_passed_through_untouched():
    """Every event that never left its own context, and every project that shares one class
    across buses — nothing is rebuilt and the instance is the one published."""
    wire = "execution.v1.run_advanced"
    shared = _declaring(wire, "shared")
    seen: list[str] = []
    bus = _listening("catalog", shared, seen)

    published = shared(reason="fitted")
    assert Subscriber(bus).as_known_by(bus, published) is published


def test_a_bus_that_does_not_know_the_name_leaves_the_event_alone():
    wire = "execution.v1.run_advanced"
    stranger = BoundedContext("stranger", log_after_execution=False)
    published = _declaring(wire, "execution")(reason="fitted")

    assert Subscriber(stranger).as_known_by(stranger, published) is published
    assert Subscriber(stranger).handle(published) == []


# --- one bus failing never keeps the event from the others ------------------------------------


def test_a_failing_bus_does_not_keep_the_event_from_the_buses_after_it(feature_bus, heard):
    """The failing bus comes first; the one after it still hears the event, and the failure
    comes out as itself once both ran."""
    from .models import failing_bus

    subscriber = Subscriber(failing_bus("first"), feature_bus)

    try:
        subscriber.handle(TicketClosed(reason="partial"))
    except RuntimeError as error:
        assert str(error) == "down"
    else:
        raise AssertionError("the failure of the first bus was swallowed")
    assert heard["support"] == ["partial"]


def test_several_failing_buses_come_out_together_after_every_bus_ran(feature_bus, heard):
    from .models import failing_bus

    subscriber = Subscriber(failing_bus("one"), feature_bus, failing_bus("two"))

    try:
        subscriber.handle(TicketClosed(reason="twice"))
    except ExceptionGroup as group:
        assert [str(one) for one in group.exceptions] == ["down", "down"]
    else:
        raise AssertionError("two failures came out as none")
    assert heard["support"] == ["twice"]


def test_the_async_subscriber_isolates_the_buses_the_same_way(feature_bus, heard):
    from .models import failing_bus

    subscriber = Subscriber(failing_bus("one"), feature_bus, failing_bus("two"))

    async def handled() -> None:
        await subscriber.get_async_subscriber().handle(TicketClosed(reason="async"))

    try:
        asyncio.run(handled())
    except ExceptionGroup as group:
        assert len(group.exceptions) == 2
    else:
        raise AssertionError("two failures came out as none")
    assert heard["support"] == ["async"]


# --- a redelivery runs again only the bus that failed -----------------------------------------


@dataclass(kw_only=True)
class StockReserved(DomainEvent):
    name = "warehouse.stock.v1.reserved"
    order_id: str = ""


def _two_buses(ran: list[str], failing: list[bool]) -> tuple[BoundedContext, BoundedContext]:
    billing = BoundedContext("receipts-billing", log_after_execution=False)
    shipping = BoundedContext("receipts-shipping", log_after_execution=False)

    @billing.feature(StockReserved)
    class Bill(Feature):
        def execute(self, dto: StockReserved) -> None:
            ran.append("bill")

    @shipping.feature(StockReserved)
    class Ship(Feature):
        def execute(self, dto: StockReserved) -> None:
            ran.append("ship")
            if failing and failing.pop(0):
                raise RuntimeError("the carrier did not answer")

    return billing, shipping


def test_with_receipts_a_redelivery_runs_only_the_bus_that_failed():
    from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue

    ran: list[str] = []
    subscriber = Subscriber(*_two_buses(ran, [True, False]), receipts=InMemoryKeyValue())
    event = StockReserved(order_id="O-1")

    try:
        subscriber.handle(event)
    except RuntimeError:
        pass
    subscriber.handle(event)  # the relay delivers it again

    assert ran == ["bill", "ship", "ship"]


def test_without_receipts_every_bus_runs_again():
    ran: list[str] = []
    subscriber = Subscriber(*_two_buses(ran, [True, False]))
    event = StockReserved(order_id="O-2")

    try:
        subscriber.handle(event)
    except RuntimeError:
        pass
    subscriber.handle(event)

    assert ran == ["bill", "ship", "bill", "ship"]


def test_the_async_subscriber_keeps_the_same_receipts():
    from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue

    ran: list[str] = []
    subscriber = Subscriber(*_two_buses(ran, [True, False]), receipts=InMemoryKeyValue())
    event = StockReserved(order_id="O-3")

    async def deliveries() -> None:
        handler = subscriber.get_async_subscriber()
        try:
            await handler.handle(event)
        except RuntimeError:
            pass
        await handler.handle(event)

    asyncio.run(deliveries())

    assert ran == ["bill", "ship", "ship"]
