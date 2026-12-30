"""One move, whichever class a file imports it as: the core brings the moves, and each module what
it adds to them.

    stock_move(lines) ── stock_move_delivery(route, boxes, seal, stops)     the delivery module
                     └─ stock_move_fiscal(code)                             the fiscal module
    stock_incident.delivery_id → stock_move_delivery        another entity names a delivery

Runs in memory, on SQLite and, with `SINCPRO_POSTGRES_URL`, on PostgreSQL.
"""

import json
from dataclasses import dataclass, field

import pytest
from sqlalchemy import Column, ForeignKey, Integer, MetaData, Table, Text
from sqlalchemy.orm import registry

from sincpro_framework import Preview, UseFramework
from sincpro_framework.common.ids import new_entity_id
from sincpro_framework.data_layer.orm import (
    Orphans,
    Repository,
    TableRelation,
    map_aggregates,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import (
    entity_table,
    external_key_table,
)
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Condition,
    Criteria,
    Entity,
    EntityID,
    EntityImports,
    ExternalKey,
    Import,
    ImportFormat,
    ImportMode,
    Operator,
    ResponseImport,
    Specification,
    check,
)
from sincpro_framework.ddd import exceptions as ddd_exceptions
from sincpro_framework.plugins.auth import AccessControl

from .engines import ENGINES, fresh


@dataclass
class Line(Entity):
    move_id: str = ""
    product: str = ""
    quantity: int = 1


@dataclass
class Move(Entity):
    number: str = ""
    note: str = ""
    returned_id: "EntityID[Move] | None" = None
    """The move this one gives back."""
    lines: list[Line] = field(default_factory=list)

    @classmethod
    def DEFAULT_GET_ID(cls) -> str:
        return "number"


@dataclass
class Stop(Entity):
    delivery_id: str = ""
    street: str = ""


@dataclass
class MoveDelivery(Move):
    route: str = field(default="", metadata={"label": {"default": "Route", "es": "Ruta"}})
    boxes: int = 1
    seal: str | None = field(default=None, metadata={"label": {"default": "Number"}})
    """What closes the truck, never on two deliveries: shown under the name of a field the move
    has."""
    stops: list[Stop] = field(default_factory=list)

    @check(lambda delivery: delivery.boxes)
    def carries_something(self) -> None:
        if self.boxes < 1:
            raise ddd_exceptions.InvalidValue("a delivery carries at least one box")


@dataclass
class MoveFiscal(Move):
    code: str | None = None


@dataclass
class Incident(Entity):
    text: str = ""
    delivery_id: "EntityID[MoveDelivery] | None" = None


@dataclass
class StockExternalKey(ExternalKey):
    pass


stock_tables = registry(metadata=MetaData())
map_aggregates(
    stock_tables,
    {
        Move: entity_table(
            "stock_move",
            stock_tables.metadata,
            Column("number", Text, unique=True),
            Column("note", Text),
            Column("returned_id", Text, ForeignKey("stock_move.id")),
        ),
        Line: entity_table(
            "stock_line",
            stock_tables.metadata,
            Column("move_id", Text, ForeignKey("stock_move.id")),
            Column("product", Text),
            Column("quantity", Integer),
        ),
        StockExternalKey: external_key_table("stock_external_keys", stock_tables.metadata),
    },
    relations={
        Move: {"lines": TableRelation.foreign_key(Line, "move_id", orphans=Orphans.DELETE)}
    },
)
map_aggregates(
    stock_tables,
    {
        MoveDelivery: Table(
            "stock_move_delivery",
            stock_tables.metadata,
            Column("id", Text, ForeignKey("stock_move.id"), primary_key=True),
            Column("route", Text),
            Column("boxes", Integer),
            Column("seal", Text, unique=True),
        ),
        Stop: entity_table(
            "stock_stop",
            stock_tables.metadata,
            Column("delivery_id", Text, ForeignKey("stock_move_delivery.id")),
            Column("street", Text),
        ),
        Incident: entity_table(
            "stock_incident",
            stock_tables.metadata,
            Column("text", Text),
            Column("delivery_id", Text, ForeignKey("stock_move_delivery.id")),
        ),
    },
    relations={
        MoveDelivery: {
            "stops": TableRelation.foreign_key(Stop, "delivery_id", orphans=Orphans.DELETE)
        }
    },
)
map_aggregates(
    stock_tables,
    {
        MoveFiscal: Table(
            "stock_move_fiscal",
            stock_tables.metadata,
            Column("id", Text, ForeignKey("stock_move.id"), primary_key=True),
            Column("code", Text),
        )
    },
)


WHOLE_DELIVERY = Criteria(
    specification=Specification({"lines": Criteria(), "stops": Criteria()})
)


class CommandImportMoves(Import[Move, ResponseImport]):
    format: ImportFormat = ImportFormat.CSV


class CommandImportDeliveries(Import[MoveDelivery, ResponseImport]):
    format: ImportFormat = ImportFormat.CSV


class CommandImportFiscals(Import[MoveFiscal, ResponseImport]):
    format: ImportFormat = ImportFormat.CSV


class CommandImportIncidents(Import[Incident, ResponseImport]):
    format: ImportFormat = ImportFormat.CSV


@pytest.fixture(params=["memory", *ENGINES])
def store(request) -> MemoryRepository | Repository:
    if request.param == "memory":
        return MemoryRepository()
    return Repository(fresh(request.param, stock_tables.metadata, enforce_foreign_keys=True))


@pytest.fixture
def stock(store: MemoryRepository | Repository) -> UseFramework:
    bus = UseFramework("stock", log_after_execution=False)
    bus.add_dependency("repository", store)

    @bus.feature(
        [
            CommandImportMoves,
            CommandImportDeliveries,
            CommandImportFiscals,
            CommandImportIncidents,
        ]
    )
    class StockImports(EntityImports[Move]):
        external_keys = StockExternalKey

    return bus


# ── the core's file, then the module's ─────────────────────────────────────────


@pytest.mark.parametrize("key", ["@key", "id", "number"])
def test_the_file_of_a_module_adds_to_the_move_the_core_imported(stock, store, key):
    name = {"@key": "move_1", "id": new_entity_id(), "number": "F-1"}[key]
    stock(
        CommandImportMoves(content=f"{key},note\n{name},fragile\n".encode()), ResponseImport
    )

    done = stock(
        CommandImportDeliveries(content=f"{key},route\n{name},R7\n".encode()), ResponseImport
    )

    [move] = store.fetch_all(Move)
    assert (type(move), move.note, move.route) == (MoveDelivery, "fragile", "R7")
    assert (done.created, done.updated) == (0, 1)


@pytest.mark.parametrize("key", ["@key", "id", "number"])
def test_the_file_of_the_core_finds_the_move_a_module_imported(stock, store, key):
    name = {"@key": "move_1", "id": new_entity_id(), "number": "F-1"}[key]
    stock(
        CommandImportDeliveries(content=f"{key},route\n{name},R7\n".encode()), ResponseImport
    )

    done = stock(
        CommandImportMoves(content=f"{key},note\n{name},fragile\n".encode()), ResponseImport
    )

    [move] = store.fetch_all(Move)
    assert (type(move), move.note, move.route) == (MoveDelivery, "fragile", "R7")
    assert (done.created, done.updated) == (0, 1)


def test_a_key_is_stored_for_the_move_whichever_class_was_imported(stock, store):
    stock(CommandImportDeliveries(content=b"@key,route\nmove_1,R7\n"), ResponseImport)

    assert [one.entity_type for one in store.fetch_all(StockExternalKey)] == ["Move"]


def test_a_key_stored_under_the_class_of_a_module_finds_the_move_too(stock, store):
    delivery = MoveDelivery(number="F-1", route="R7")
    store.save(delivery)
    store.save(
        StockExternalKey(
            origin="import",
            entity_type="MoveDelivery",
            entity_id=str(delivery.id),
            key="move_1",
        )
    )

    stock(CommandImportMoves(content=b"@key,note\nmove_1,fragile\n"), ResponseImport)

    [move] = store.fetch_all(Move)
    assert (move.id, move.note, move.route) == (delivery.id, "fragile", "R7")


def test_a_key_stored_under_two_classes_of_one_move_names_that_move(stock, store):
    move = MoveFiscal(number="F-1", code="A1")
    store.save(move)
    store.save(
        [
            StockExternalKey(
                origin="import", entity_type=name, entity_id=str(move.id), key="move_1"
            )
            for name in ("Move", "MoveDelivery")
        ]
    )

    done = stock(CommandImportFiscals(content=b"@key,code\nmove_1,A2\n"), ResponseImport)

    assert (done.created, done.updated) == (0, 1)
    assert [one.code for one in store.fetch_all(MoveFiscal)] == ["A2"]


def test_a_move_two_modules_extend_is_one_move_after_the_file_of_each(stock, store):
    if isinstance(store, MemoryRepository):
        pytest.skip("a store in memory holds a record as one class")
    stock(CommandImportMoves(content=b"number,code\nF-1,A9\n"), ResponseImport)

    stock(CommandImportDeliveries(content=b"number,route\nF-1,R7\n"), ResponseImport)

    [delivery] = store.fetch_all(MoveDelivery)
    [fiscal] = store.fetch_all(MoveFiscal)
    assert (delivery.id, delivery.route, fiscal.code) == (fiscal.id, "R7", "A9")


def test_a_module_brings_its_own_list_and_leaves_the_lines_of_the_move(stock, store):
    store.save(Move(number="F-1", lines=[Line(product="ink", quantity=3)]))
    rows = [{"number": "F-1", "route": "R7", "stops": [{"street": "north"}]}]

    done = stock(
        CommandImportDeliveries(content=json.dumps(rows).encode(), format=ImportFormat.JSON),
        ResponseImport,
    )

    [delivery] = store.fetch_all(MoveDelivery, WHOLE_DELIVERY)
    assert (done.updated, [one.street for one in delivery.stops]) == (1, ["north"])
    assert [(one.product, one.quantity) for one in delivery.lines] == [("ink", 3)]


def test_the_same_file_of_a_module_imported_again_changes_nothing(stock, store):
    stock(CommandImportMoves(content=b"number\nF-1\nF-2\n"), ResponseImport)
    deliveries = CommandImportDeliveries(content=b"number,route\nF-1,R7\nF-2,\n")

    first = stock(deliveries, ResponseImport)
    again = stock(deliveries, ResponseImport)

    assert (first.created, first.updated, first.unchanged) == (0, 2, 0)
    assert (again.created, again.updated, again.unchanged) == (0, 0, 2)


def test_mode_counts_a_move_of_the_core_as_one_that_exists(stock, store):
    stock(CommandImportMoves(content=b"number\nF-1\n"), ResponseImport)
    deliveries = b"number,route\nF-1,R7\n"

    with pytest.raises(ddd_exceptions.ImportRefused, match="F-1' exists already"):
        stock(
            CommandImportDeliveries(content=deliveries, mode=ImportMode.CREATE),
            ResponseImport,
        )
    done = stock(
        CommandImportDeliveries(content=deliveries, mode=ImportMode.UPDATE), ResponseImport
    )

    assert done.updated == 1


# ── what the core's file says of a module ──────────────────────────────────────


def test_a_column_of_a_module_makes_each_move_that_fills_it_a_record_of_that_module(
    stock, store
):
    stock(CommandImportMoves(content=b"number\nF-1\n"), ResponseImport)

    done = stock(
        CommandImportMoves(content=b"number,Ruta,code\nF-1,R7,\nF-2,R9,\nF-3,,A9\nF-4,,\n"),
        ResponseImport,
    )

    assert (done.created, done.updated, done.ignored) == (3, 1, [])
    assert {
        one.number: (type(one), getattr(one, "route", None), getattr(one, "code", None))
        for one in store.fetch_all(Move)
    } == {
        "F-1": (MoveDelivery, "R7", None),
        "F-2": (MoveDelivery, "R9", None),
        "F-3": (MoveFiscal, None, "A9"),
        "F-4": (Move, None, None),
    }


def test_the_list_of_a_module_is_not_read_from_the_file_of_the_core(stock, store):
    rows = [{"number": "F-1", "stops": [{"street": "north"}]}]

    done = stock(
        CommandImportMoves(content=json.dumps(rows).encode(), format=ImportFormat.JSON),
        ResponseImport,
    )

    assert (done.created, done.ignored) == (1, ["stops"])
    assert [type(one) for one in store.fetch_all(Move)] == [Move]


def test_a_store_in_memory_reads_what_a_module_adds_as_a_database_does():
    @dataclass
    class Crate(Entity):
        number: str = ""

    @dataclass
    class CrateDelivery(Crate):
        route: str = ""
        stops: list[Stop] = field(default_factory=list)

    class CommandImportCrates(Import[Crate, ResponseImport]):
        format: ImportFormat = ImportFormat.JSON

    store = MemoryRepository().extended(Crate, CrateDelivery)
    stock = UseFramework("stock", log_after_execution=False)
    stock.add_dependency("repository", store)
    stock.feature(CommandImportCrates)(EntityImports[Crate])
    rows = [{"number": "C-1", "route": "R7", "stops": [{"street": "north"}]}]

    done = stock(CommandImportCrates(content=json.dumps(rows).encode()), ResponseImport)

    [delivery] = store.fetch_all(CrateDelivery)
    assert (delivery.number, delivery.route, delivery.stops) == ("C-1", "R7", [])
    assert done.ignored == ["stops"]


def test_a_header_names_the_value_of_a_module_and_not_the_list_of_another():
    @dataclass
    class Parcel(Entity):
        number: str = ""

    @dataclass
    class ParcelDelivery(Parcel):
        route: str = field(default="", metadata={"label": {"default": "Way"}})

    @dataclass
    class ParcelTour(Parcel):
        stops: list[Stop] = field(
            default_factory=list, metadata={"label": {"default": "Way"}}
        )

    class CommandImportParcels(Import[Parcel, ResponseImport]):
        format: ImportFormat = ImportFormat.CSV

    store = MemoryRepository().extended(Parcel, ParcelDelivery, ParcelTour)
    stock = UseFramework("stock", log_after_execution=False)
    stock.add_dependency("repository", store)
    stock.feature(CommandImportParcels)(EntityImports[Parcel])

    done = stock(CommandImportParcels(content=b"number,Way\nP-1,R7\n"), ResponseImport)

    assert done.ignored == []
    assert [one.route for one in store.fetch_all(ParcelDelivery)] == ["R7"]


def test_a_header_the_move_and_a_module_share_is_the_move_s(stock, store):
    stock(CommandImportMoves(content=b"Number,Route\nF-1,R7\n"), ResponseImport)

    [delivery] = store.fetch_all(MoveDelivery)
    assert (delivery.number, delivery.seal, delivery.route) == ("F-1", None, "R7")


def test_a_blank_cell_clears_the_route_of_a_delivery_and_leaves_a_plain_move_as_it_is(
    stock, store
):
    stock(CommandImportMoves(content=b"number,route\nF-1,R7\nF-2,\n"), ResponseImport)

    done = stock(CommandImportMoves(content=b"number,route\nF-1,\nF-2,\n"), ResponseImport)

    moves = {one.number: one for one in store.fetch_all(Move)}
    assert type(moves["F-1"]) is MoveDelivery and moves["F-1"].route == ""
    assert type(moves["F-2"]) is Move
    assert (done.updated, done.unchanged) == (1, 1)


@pytest.mark.parametrize(
    ("rows", "refused_at"),
    [("F-1,R7,A9\n", "#/content/2/code"), ("F-1,R7,\nF-1,,A9\n", "#/content/3/code")],
    ids=["one row", "two rows"],
)
def test_a_move_given_the_columns_of_two_modules_no_class_holds_is_refused_at_its_cell(
    stock, store, rows, refused_at
):
    done = stock(
        CommandImportMoves(
            content=f"number,route,code\n{rows}F-2,R9,\n".encode(), skip_invalid=True
        ),
        ResponseImport,
    )

    [refused] = done.skipped
    assert refused.pointer == refused_at and "no one class holds" in refused.detail
    assert "F-2" in [one.number for one in store.fetch_all(MoveDelivery)]
    assert not store.fetch_all(MoveFiscal)


@pytest.mark.parametrize("batch_size", [500, 1])
def test_a_move_two_rows_name_is_the_record_both_need(stock, store, batch_size):
    stock(CommandImportMoves(content=b"number\nF-1\n"), ResponseImport)

    stock(
        CommandImportMoves(
            content=b"number,note,route\nF-1,fragile,\nF-1,fragile,R7\nF-2,,\nF-2,,R9\n",
            batch_size=batch_size,
        ),
        ResponseImport,
    )

    assert {(one.number, one.note, one.route) for one in store.fetch_all(MoveDelivery)} == {
        ("F-1", "fragile", "R7"),
        ("F-2", "", "R9"),
    }
    assert len(store.fetch_all(Move)) == 2


# ── nothing half done ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("stored", [True, False], ids=["a stored move", "a new move"])
@pytest.mark.parametrize(
    ("above", "saved"),
    [("fragile,,", (Move, "fragile")), ("fragile,R1,2", (MoveDelivery, "fragile"))],
    ids=["a move", "a delivery"],
)
def test_a_refused_row_leaves_the_row_above_that_it_repeats_as_it_was(
    stock, store, stored, above, saved
):
    if stored:
        store.save(saved[0](number="F-1", note="old"))

    done = stock(
        CommandImportMoves(
            content=f"number,note,route,boxes\nF-1,{above}\nF-1,heavy,R7,0\n".encode(),
            skip_invalid=True,
        ),
        ResponseImport,
    )

    assert [one.pointer for one in done.skipped] == ["#/content/3/boxes"]
    [move] = store.fetch_all(Move)
    assert (type(move), move.note) == saved
    assert getattr(move, "route", "R1") == "R1"


def test_a_dry_run_counts_the_moves_it_would_take_up_and_takes_up_none(stock, store):
    stock(CommandImportMoves(content=b"number\nF-1\n"), ResponseImport)
    deliveries = b"number,route\nF-1,R7\nF-2,R9\n"

    preview = stock(CommandImportDeliveries(content=deliveries, dry_run=True), Preview)

    assert preview.text.startswith("Would create 1, update 1 and leave 0 unchanged")
    assert [type(one) for one in store.fetch_all(Move)] == [Move]


def test_a_dry_run_leaves_the_lines_of_a_move_it_would_take_up_as_they_were(stock, store):
    line = Line(product="ink", quantity=3)
    store.save(Move(number="F-1", lines=[line]))
    rows = [{"number": "F-1", "route": "R7", "lines": [{"id": str(line.id), "quantity": 9}]}]

    stock(
        CommandImportDeliveries(
            content=json.dumps(rows).encode(), format=ImportFormat.JSON, dry_run=True
        ),
        Preview,
    )

    [move] = store.fetch_all(
        Move, Criteria(specification=Specification({"lines": Criteria()}))
    )
    assert [one.quantity for one in move.lines] == [3]


def test_a_move_a_rule_of_the_module_refuses_is_left_as_the_core_has_it(stock, store):
    stock(CommandImportMoves(content=b"number\nF-1\nF-2\n"), ResponseImport)

    done = stock(
        CommandImportDeliveries(
            content=b"number,route,boxes\nF-1,R7,0\nF-2,R7,2\n", skip_invalid=True
        ),
        ResponseImport,
    )

    assert [one.pointer for one in done.skipped] == ["#/content/2/boxes"]
    assert {one.number: type(one) for one in store.fetch_all(Move)} == {
        "F-1": Move,
        "F-2": MoveDelivery,
    }


def test_a_delivery_the_store_refuses_is_left_as_the_move_the_core_has(stock, store):
    if isinstance(store, MemoryRepository):
        pytest.skip("a store in memory holds no column unique")
    stock(CommandImportMoves(content=b"number\nF-1\nF-2\nF-3\n"), ResponseImport)

    done = stock(
        CommandImportDeliveries(
            content=b"number,seal\nF-1,S1\nF-2,S1\nF-3,S3\n", skip_invalid=True
        ),
        ResponseImport,
    )

    assert (done.updated, [one.pointer for one in done.skipped]) == (2, ["#/content/3"])
    assert {one.number: type(one) for one in store.fetch_all(Move)} == {
        "F-1": MoveDelivery,
        "F-2": Move,
        "F-3": MoveDelivery,
    }


@pytest.mark.parametrize(
    ("command", "rows"),
    [
        (CommandImportDeliveries, "F-1,fragile,R7\n"),
        (CommandImportMoves, "F-1,fragile,R7\n"),
        (CommandImportMoves, "F-1,fragile,\nF-1,fragile,R7\n"),
    ],
    ids=["the module's file", "the core's file", "the core's file, in two rows"],
)
def test_a_rule_of_the_module_says_which_deliveries_a_file_writes(
    stock, store, command, rows
):
    store.save([MoveDelivery(number="F-1", route="R1"), Move(number="F-2")])
    auth = AccessControl()
    auth.record_rule(MoveDelivery, Condition(field="route", value="R7"), name="one route")
    auth.on(stock)

    done = stock(
        command(content=f"number,note,route\n{rows}F-2,,R7\n".encode(), skip_invalid=True),
        ResponseImport,
    )

    assert done.skipped[0].pointer == "#/content/2/number"
    assert {one.number: (one.note, one.route) for one in store.fetch_all(MoveDelivery)} == {
        "F-1": ("", "R1"),
        "F-2": ("", "R7"),
    }


@pytest.mark.parametrize(
    "rows",
    ["F-1,heavy,\n", "F-1,heavy,\nF-1,heavier,\n"],
    ids=["one row", "two rows"],
)
def test_a_blank_cell_clears_no_route_of_a_delivery_a_rule_leaves_out(stock, store, rows):
    store.save(
        [MoveDelivery(number="F-1", route="R1"), MoveDelivery(number="F-2", route="R2")]
    )
    auth = AccessControl()
    auth.record_rule(
        MoveDelivery,
        Condition(field="route", operator=Operator.NE, value="R1"),
        name="every route but one",
    )
    auth.on(stock)

    done = stock(
        CommandImportMoves(
            content=f"number,note,route\n{rows}F-2,heavy,\nF-3,heavy,\n".encode(),
            skip_invalid=True,
        ),
        ResponseImport,
    )

    assert done.skipped[0].pointer == "#/content/2/number"
    assert {
        one.number: (one.note, getattr(one, "route", None)) for one in store.fetch_all(Move)
    } == {"F-1": ("", "R1"), "F-2": ("heavy", ""), "F-3": ("heavy", None)}


# ── who names a move ───────────────────────────────────────────────────────────


def test_a_delivery_names_a_move_above_it_in_the_file(stock, store):
    stock(
        CommandImportDeliveries(content=b"number,returned_id\nF-1,\nF-2,F-1\n"),
        ResponseImport,
    )

    moves = {one.number: one for one in store.fetch_all(Move)}
    assert moves["F-2"].returned_id == moves["F-1"].id


def test_a_delivery_is_named_by_the_key_the_core_gave_its_move(stock, store):
    stock(
        CommandImportMoves(content=b"@key,number\nmove_1,F-1\nmove_2,F-2\n"), ResponseImport
    )
    stock(CommandImportDeliveries(content=b"@key,route\nmove_1,R7\n"), ResponseImport)

    done = stock(
        CommandImportIncidents(
            content=b"text,delivery_id/@key\nbroken,move_1\nlate,move_2\n", skip_invalid=True
        ),
        ResponseImport,
    )

    [delivery] = store.fetch_all(MoveDelivery)
    [incident] = store.fetch_all(Incident)
    assert (incident.text, incident.delivery_id) == ("broken", delivery.id)
    assert [(one.pointer, one.detail) for one in done.skipped] == [
        ("#/content/3/delivery_id", "no MoveDelivery has @key 'move_2'")
    ]
