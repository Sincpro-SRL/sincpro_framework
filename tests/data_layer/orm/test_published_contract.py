"""What a client is published of an entity: what the store that keeps it knows, and the fields the
installed modules add, from the start — never what the process happened to read.

The incident: a module added a field to an entity it does not own and the exported contract did
not have it. An export runs in a process that reads nothing, and a store said what it knew of a
class when it read it. The running service published the field after its first reading, under the
version the model had without it: the generated client never had the field, and a client holding
the old model was told, on every read, that it was up to date.
"""

import contextlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field, make_dataclass
from typing import Any, NamedTuple

from sqlalchemy import Column, ForeignKey, MetaData, Table, Text
from sqlalchemy.orm import registry
from structlog.testing import capture_logs

from sincpro_framework import UseFramework
from sincpro_framework.data_layer.orm import TypedJson, map_aggregates, map_events
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.repository import Repository
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import (
    entity_table,
    event_table,
)
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Criteria,
    DomainEvent,
    Entity,
    EntityID,
    EntityReads,
    ResponsePaginatedQuery,
    Search,
    Sort,
    exceptions,
)
from sincpro_framework.ddd.metamodel import contract_of, model_of
from sincpro_framework.ddd.metamodel.services.contract import classes_in
from sincpro_framework.entrypoints import FastApiGateway, client_contracts, rest

from .engines import fresh


class Core(NamedTuple):
    """The classes of one core: each test has its own, so no other test extends them."""

    Partner: Any
    Move: Any
    StockEvent: Any


def a_core() -> Core:
    """A move of a partner, and the base of the events of its context."""

    @dataclass(kw_only=True)
    class Partner(Entity):
        name: str = ""

    @dataclass(kw_only=True)
    class Move(Entity):
        number: str = ""
        partner_id: str | None = None
        partner: Partner | None = None

    @dataclass(kw_only=True)
    class StockEvent(DomainEvent):
        pass

    return Core(Partner, Move, StockEvent)


@dataclass(kw_only=True)
class Size:
    """How big a delivery is: a value object of the module."""

    width: int = 0


def a_module_over(core: Core, label: str = "Route") -> Any:
    """What a module declares over a move it does not own: a text, a value object and the key of
    another record."""

    @dataclass(kw_only=True)
    class MoveDelivery(core.Move):
        route: str = field(default="", metadata={"label": {"default": label}})
        size: Size = field(default_factory=Size)
        carrier_id: EntityID[core.Partner] = ""

    return MoveDelivery


ADDED = ("route", "size", "carrier_id")
"""The fields of the module."""


class Stock(NamedTuple):
    """A core mapped to a database, and what a module needs to map itself after it."""

    core: Core
    metadata: MetaData
    mapper: registry


def the_tables_of(core: Core, metadata: MetaData) -> dict[Any, Table]:
    partners = entity_table("partner", metadata, Column("name", Text))
    moves = entity_table(
        "move",
        metadata,
        Column("number", Text),
        Column("partner_id", Text, ForeignKey("partner.id")),
    )
    return {core.Partner: partners, core.Move: moves}


def a_stock() -> Stock:
    core, metadata, mapper = a_core(), MetaData(), registry()
    map_aggregates(mapper, the_tables_of(core, metadata))
    map_events(mapper, core.StockEvent, event_table("stock_events", metadata))
    return Stock(core, metadata, mapper)


def install_a_module(stock: Stock, label: str = "Route") -> Any:
    """The module, mapped after the core by a call of its own; its table asks for every value."""
    MoveDelivery = a_module_over(stock.core, label)
    table = Table(
        "move_delivery",
        stock.metadata,
        Column("id", Text, ForeignKey("move.id"), primary_key=True),
        Column("route", Text, nullable=False),
        Column("size", TypedJson(Size), nullable=False),
        Column("carrier_id", Text, ForeignKey("partner.id"), nullable=False),
    )
    map_aggregates(stock.mapper, {MoveDelivery: table})
    return MoveDelivery


class Service(NamedTuple):
    """A service that lists the moves and their events, and what each list is asked with."""

    bus: Any
    QueryMoves: Any
    QueryEvents: Any


def a_service_over(repository: Any, core: Core) -> Service:
    class ResponseMoves(ResponsePaginatedQuery):
        moves: list[core.Move]

    class ResponseEvents(ResponsePaginatedQuery):
        events: list[core.StockEvent]

    class QueryMoves(Search[core.Move, ResponseMoves]):
        pass

    class QueryEvents(Search[core.StockEvent, ResponseEvents]):
        pass

    bus = UseFramework("stock", log_after_execution=False)
    bus.add_dependency("repository", repository)

    @bus.feature(QueryMoves)
    @rest.get("/moves")
    class Moves(EntityReads[core.Move]):
        pass

    @bus.feature(QueryEvents)
    @rest.get("/events")
    class Events(EntityReads[core.StockEvent]):
        pass

    return Service(bus, QueryMoves, QueryEvents)


def the_version_of(entity: Any) -> str:
    return contract_of(entity)["x-sincpro"]["version"]


def what_each_field_holds(entity: Any) -> dict[str, Any]:
    """The JSON Schema of each property of the contract: what a client's own types are made of."""
    return {
        name: {key: value for key, value in published.items() if key != "x-sincpro"}
        for name, published in contract_of(entity)["properties"].items()
    }


def what_a_criteria_asks(entity: Any, name: str) -> dict[str, Any]:
    """What the contract says a criteria may do with one field of `entity`."""
    published = contract_of(entity)["properties"][name]["x-sincpro"]
    said = ("ops", "sortable", "groupable", "aggregates")
    return {key: published[key] for key in said if key in published}


# ── the fields a module adds ──────────────────────────────────────────────────


def test_the_fields_of_a_module_are_published_before_anything_is_read():
    stock = a_stock()
    install_a_module(stock)

    published = contract_of(stock.core.Move)

    assert published["properties"]["route"]["title"] == "Route"
    for name in ADDED:
        assert published["properties"][name]["x-sincpro"]["owner"] == "MoveDelivery"
        # A move that is not a delivery has none of them, whatever the table of the module asks.
        assert {"type": "null"} in published["properties"][name]["anyOf"]
        assert name not in published["required"]
    assert "is null" in what_a_criteria_asks(stock.core.Move, "route")["ops"]


def test_a_module_is_published_the_same_over_a_database_and_in_memory():
    stock, core = a_stock(), a_core()
    install_a_module(stock)
    MemoryRepository().extended(core.Move, a_module_over(core))

    of_the_database = what_each_field_holds(stock.core.Move)
    in_memory = what_each_field_holds(core.Move)

    assert [in_memory[name] for name in ADDED] == [of_the_database[name] for name in ADDED]


def test_what_a_field_of_a_module_points_at_is_published_beside_it():
    """The incident: the relation a module adds pointed at a definition the contract did not
    have, as only the core's own relations were followed."""
    core = a_core()

    @dataclass(kw_only=True)
    class Vehicle(Entity):
        plate: str = ""

    @dataclass(kw_only=True)
    class Carrier(Entity):
        vehicles: list[Vehicle] = field(default_factory=list)

    @dataclass(kw_only=True)
    class MoveDelivery(core.Move):
        carrier: Carrier | None = None

    MemoryRepository().extended(core.Move, MoveDelivery)
    published = contract_of(core.Move)

    assert {"$ref": "#/$defs/Carrier"} in published["properties"]["carrier"]["anyOf"]
    assert {"Partner", "Carrier", "Vehicle"} <= set(published["$defs"])


def test_what_a_module_defines_is_known_by_its_class():
    """A document that joins contexts asks it, to tell this `Size` from another context's."""
    core = a_core()
    MemoryRepository().extended(core.Move, a_module_over(core))

    assert classes_in(core.Move)["Size"] is Size
    assert set(contract_of(core.Move)["$defs"]) <= set(classes_in(core.Move))


def test_a_reading_changes_nothing_of_the_contract(engine_url):
    stock = a_stock()
    MoveDelivery = install_a_module(stock)
    repository = Repository(fresh(engine_url, stock.metadata))
    carrier = stock.core.Partner(name="DHL")
    with repository.context() as unit:
        unit.save(carrier)
        unit.save(MoveDelivery(route="R-1", carrier_id=carrier.id))
        unit.save(stock.core.StockEvent())
    service = a_service_over(repository, stock.core)
    gateway = FastApiGateway([service.bus])

    before = json.dumps(client_contracts(gateway)["stock"])
    [move] = service.bus(service.QueryMoves(criteria=Criteria())).moves
    [event] = service.bus(service.QueryEvents(criteria=Criteria())).events

    assert (move.route, type(event)) == ("R-1", stock.core.StockEvent)
    assert json.dumps(client_contracts(gateway)["stock"]) == before


def test_a_reading_in_memory_changes_nothing_of_the_contract():
    core = a_core()
    MoveDelivery = a_module_over(core)
    repository = MemoryRepository().extended(core.Move, MoveDelivery)
    repository.save(MoveDelivery(route="R-1"))
    service = a_service_over(repository, core)
    gateway = FastApiGateway([service.bus])

    before = client_contracts(gateway)["stock"]
    [move] = service.bus(service.QueryMoves(criteria=Criteria())).moves

    assert move.route == "R-1"
    assert client_contracts(gateway)["stock"] == before


def test_what_a_database_keeps_is_published_whatever_is_read_in_memory():
    move = a_stock().core.Move
    before = contract_of(move)

    MemoryRepository().search(move, Criteria())

    assert contract_of(move) == before
    assert before["properties"]["partner"]["x-sincpro"]["navigable"] is True


def test_what_a_database_keeps_is_published_without_what_only_memory_extends_it_with():
    """A test extends a mapped entity with a class no table holds, in the process of the others."""
    core = a_stock().core

    MemoryRepository().extended(core.Move, a_module_over(core))

    assert not set(ADDED) & set(contract_of(core.Move)["properties"])


def test_a_field_that_is_not_published_defines_nothing_in_the_contract():
    """The incident: what only memory extends a mapped move with pointed at another class named
    like its partner, and the contract defined that one in place of the partner of the core.
    """
    move = a_stock().core.Move
    before = contract_of(move)["$defs"]
    Homonym = make_dataclass("Partner", [("plate", str, "")], bases=(Entity,), kw_only=True)
    Vehicle = make_dataclass("Vehicle", [("plate", str, "")], bases=(Entity,), kw_only=True)
    added = [("driver", Homonym | None, None), ("vehicle", Vehicle | None, None)]
    MoveInMemory = make_dataclass("MoveInMemory", added, bases=(move,), kw_only=True)

    MemoryRepository().extended(move, MoveInMemory)

    assert contract_of(move)["$defs"] == before


def test_what_a_module_points_at_takes_the_name_of_nothing_the_core_points_at():
    """The incident: the agent of a delivery is a class named like the partner of the move, and
    the contract of the move defined that one for both."""
    core = a_core()
    of_the_partner = contract_of(core.Move)["$defs"]["Partner"]
    Agent = make_dataclass("Partner", [("license", str, "")], bases=(Entity,), kw_only=True)
    MoveDelivery = make_dataclass(
        "MoveDelivery", [("agent", Agent | None, None)], bases=(core.Move,), kw_only=True
    )

    MemoryRepository().extended(core.Move, MoveDelivery)

    assert contract_of(core.Move)["$defs"]["Partner"] == of_the_partner


def test_an_entity_that_points_at_another_of_its_name_is_published_as_itself():
    """The incident: the move of a warehouse points at the move of the books, another context's
    class, and what was published of the first was the second."""
    OfTheBooks = make_dataclass("Move", [("journal", str, "")], bases=(Entity,), kw_only=True)
    fields = [("number", str, ""), ("booked_as", OfTheBooks | None, None)]
    OfTheWarehouse = make_dataclass("Move", fields, bases=(Entity,), kw_only=True)

    published = contract_of(OfTheWarehouse)

    assert {"number", "booked_as"} <= set(published["properties"])
    assert published["x-sincpro"]["version"] == model_of(OfTheWarehouse).fingerprint


def test_an_entity_kept_whole_in_a_column_is_defined_in_the_contract():
    """A client has a type of its own for it, though the table knows no relation by it."""

    @dataclass(kw_only=True)
    class Address(Entity):
        street: str = ""

    @dataclass(kw_only=True)
    class Trip(Entity):
        address: Address | None = None

    trips = entity_table("trip", MetaData(), Column("address", TypedJson(Address)))
    map_aggregates(registry(), {Trip: trips})

    assert "street" in contract_of(Trip)["$defs"]["Address"]["properties"]


def test_a_module_mapped_in_one_call_with_its_core_knows_the_relations_of_the_core():
    """The incident: the model of the delivery was compiled while the move was being mapped, and
    stayed without the key of the partner that the mapping gives the move."""
    core, metadata = a_core(), MetaData()
    MoveDelivery = make_dataclass(
        "MoveDelivery", [("route", str, "")], bases=(core.Move,), kw_only=True
    )
    deliveries = Table(
        "move_delivery",
        metadata,
        Column("id", Text, ForeignKey("move.id"), primary_key=True),
        Column("route", Text),
    )

    map_aggregates(registry(), {**the_tables_of(core, metadata), MoveDelivery: deliveries})

    assert model_of(MoveDelivery).foreign_keys == {"partner": ("partner_id", "id")}


def test_a_relation_no_store_keeps_is_published_as_one_no_filter_crosses():
    partner = contract_of(a_core().Move)["properties"]["partner"]["x-sincpro"]

    assert partner["type"] == "many2one"
    assert "navigable" not in partner


# ── the version a client compares ─────────────────────────────────────────────


def test_a_module_changes_the_version_of_the_model_and_a_reading_answers_it(engine_url):
    """A client holding the model without the fields of the module is told, by its next read, that
    the model is another one."""
    stock = a_stock()
    before, of_the_partner = the_version_of(stock.core.Move), the_version_of(
        stock.core.Partner
    )

    install_a_module(stock)
    repository = Repository(fresh(engine_url, stock.metadata))
    service = a_service_over(repository, stock.core)
    answered = service.bus(service.QueryMoves(criteria=Criteria()))

    assert the_version_of(stock.core.Move) != before
    assert answered.model_version == the_version_of(stock.core.Move)
    assert the_version_of(stock.core.Partner) == of_the_partner  # nothing extends it


def test_the_version_is_the_same_wherever_the_same_module_runs():
    def the_version_with(install: Callable[[Stock], Any]) -> str:
        stock = a_stock()
        install(stock)
        return the_version_of(stock.core.Move)

    installed = the_version_with(install_a_module)

    assert the_version_with(install_a_module) == installed
    assert the_version_with(lambda stock: install_a_module(stock, "Zone")) != installed


def test_a_module_in_memory_changes_the_version_too():
    core = a_core()
    before = the_version_of(core.Move)

    MemoryRepository().extended(core.Move, a_module_over(core))

    assert the_version_of(core.Move) != before


# ── the events of a context ───────────────────────────────────────────────────


def test_a_service_being_put_together_logs_no_new_version():
    """The incident: each module installed logged that the model of the move had changed, naming
    versions no client had been given — forty modules, forty lines at every start."""
    with capture_logs() as logs:
        stock = a_stock()
        install_a_module(stock)
        contract_of(stock.core.Move)

    assert not [one["event"] for one in logs if "changed" in one["event"]]


def a_count_of(core: Core) -> Any:
    """An event declared after its base was mapped."""

    @dataclass(kw_only=True)
    class Counted(core.StockEvent):
        quantity: int = 0

    return Counted


def test_an_event_is_published_with_the_fields_its_answers_carry(engine_url):
    """And no other: its payload and how its delivery went are columns of the table."""
    stock = a_stock()
    Counted = a_count_of(stock.core)
    published = set(contract_of(Counted)["properties"])

    repository = Repository(fresh(engine_url, stock.metadata))
    with repository.context() as unit:
        unit.save(Counted(quantity=3))
    [counted] = repository.search(stock.core.StockEvent, Criteria())

    assert set(json.loads(counted.as_json())) == published
    assert published == {*contract_of(stock.core.StockEvent)["properties"], "quantity"}


def test_a_field_of_an_event_offers_only_what_its_table_answers(engine_url):
    stock = a_stock()
    Counted = a_count_of(stock.core)
    repository = Repository(fresh(engine_url, stock.metadata))

    offered, answered = set(), set()
    for name in contract_of(Counted)["properties"]:
        if what_a_criteria_asks(Counted, name).get("sortable"):
            offered.add(name)
        with contextlib.suppress(exceptions.InvalidCriteria):
            repository.search(Counted, Criteria(order=(Sort(field=name),)))
            answered.add(name)

    assert offered == answered >= {"created_at", "entity_id", "actor"}
    assert what_a_criteria_asks(Counted, "quantity") == {}  # it rides in the row's payload
    assert what_a_criteria_asks(Counted, "updated_at") == {}  # an event is written once
    assert what_a_criteria_asks(Counted, "version") == {}


def test_mapping_the_events_changes_what_is_asked_of_them_and_never_what_they_hold():
    StockEvent = a_core().StockEvent
    held = what_each_field_holds(StockEvent)
    assert what_a_criteria_asks(StockEvent, "updated_at") != {}

    map_events(registry(), StockEvent, event_table("stock_events", MetaData()))

    assert what_a_criteria_asks(StockEvent, "updated_at") == {}
    assert what_each_field_holds(StockEvent) == held
