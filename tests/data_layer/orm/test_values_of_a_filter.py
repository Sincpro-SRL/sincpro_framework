"""What a filter compares with, read as what its field holds — whoever wrote it: a URL sends
every value as text, a form sends an empty box as `null`, a client written by hand sends anything.

    boxes > "7"             ->  boxes > 7
    boxes = 59171234567     ->  no shipment has so many; the column does not hold the number either
    due > [7]               ->  every shipment, and `dropped` says why: no date is written so
    note = null             ->  the shipments without a note

The three stores answer the same, and none fails.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import registry

from sincpro_framework import UseFramework
from sincpro_framework.data_layer import exceptions as data_exceptions
from sincpro_framework.data_layer.orm import Repository, map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import (
    entity_table,
)
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Condition,
    Count,
    Criteria,
    Entity,
    EntityReads,
    LiteralSearch,
    Operator,
    ResponsePaginatedQuery,
    matching,
)
from sincpro_framework.ddd.criteria import (
    TEXT,
    Any_,
    Grouping,
    GroupingLevel,
    Measure,
    MeasureFunction,
    Through,
)
from sincpro_framework.ddd.entity.entity_meta import OPERATORS_BY_TYPE
from sincpro_framework.ddd.field_access import FieldAccess
from sincpro_framework.ddd.metamodel import description_of
from sincpro_framework.ddd.reads.defaults import literal_criteria
from sincpro_framework.ddd.reads.readable import readable_criteria

from .engines import ENGINES, fresh

type Store = Repository | MemoryRepository


@dataclass(kw_only=True)
class Customer(Entity):
    name: str = ""


@dataclass(kw_only=True)
class Shipment(Entity):
    boxes: int = 0
    barcode: int = 0
    weight: float = 0.0
    price: Decimal = Decimal(0)
    code: str = ""
    urgent: bool = False
    due: date = date(2026, 3, 1)
    sent_at: datetime = datetime(2026, 3, 1, tzinfo=UTC)
    token: UUID = UUID(int=0)
    note: str | None = None
    floor: int | None = None
    tags: list[str] = field(default_factory=list)
    customer_id: str | None = None
    customer: Customer | None = None

    @classmethod
    def DEFAULT_LITERAL_SEARCH(cls) -> Criteria:
        return Criteria(selection=Condition(field="boxes", value=TEXT))


records = registry()
map_aggregates(
    records,
    {
        Customer: entity_table("read_customer", records.metadata, Column("name", Text)),
        Shipment: entity_table(
            "read_shipment",
            records.metadata,
            Column("boxes", Integer),
            Column("barcode", BigInteger),
            Column("weight", Float),
            Column("price", Numeric(12, 2)),
            Column("code", Text),
            Column("urgent", Boolean),
            Column("due", Date),
            Column("sent_at", DateTime(timezone=True)),
            Column("token", Uuid),
            Column("note", Text),
            Column("floor", Integer),
            Column("tags", JSON().with_variant(JSONB(), "postgresql")),
            Column("customer_id", Text, ForeignKey("read_customer.id")),
        ),
    },
)

ALL = ("a", "b", "c")


def _with_shipments(store: Store) -> Store:
    """Three shipments: the first with everything, the second with neither note nor floor, the
    third for nobody."""
    ana = Customer(id="ana", name="Ana Rojas")
    store.save(ana)
    for shipment in (
        Shipment(
            id="a",
            boxes=7,
            barcode=70,
            weight=7.5,
            price=Decimal("7.50"),
            code="7",
            urgent=True,
            due=date(2026, 3, 7),
            sent_at=datetime(2026, 3, 7, 12, tzinfo=UTC),
            token=UUID(int=7),
            note="seven",
            floor=1,
            tags=["7", "cold"],
            customer_id="ana",
            customer=ana,
        ),
        Shipment(
            id="b",
            boxes=8,
            barcode=80,
            weight=8.0,
            price=Decimal(8),
            code="eight",
            customer_id="ana",
            customer=ana,
        ),
        Shipment(id="c", boxes=-3, weight=-3.25, code="", note="", floor=0, tags=["cold"]),
    ):
        store.save(shipment)
    return store


@pytest.fixture(params=["memory", *ENGINES])
def store(request: pytest.FixtureRequest) -> Iterator[Store]:
    if request.param == "memory":
        yield _with_shipments(MemoryRepository())
        return
    database = fresh(request.param, records.metadata)
    yield _with_shipments(Repository(database))
    database.engine.dispose()


def asked(
    store: Store, name: str, operator: Operator, value: Any
) -> tuple[tuple[str, ...], list[str]]:
    """The shipments a condition finds, and why it was dropped when it was."""
    condition = Condition(field=name, operator=operator, value=value)
    found = store.search(Shipment, Criteria(selection=condition))
    return tuple(sorted(one.id for one in found)), [one.reason for one in found.dropped]


# --- the three stores ----------------------------------------------------------------------------

WRITTEN: list[Any] = [
    None,
    True,
    7,
    7.5,
    59_171_234_567,
    10**30,
    -(10**30),
    1e300,
    "",
    "7",
    "7.5",
    "eight",
    "nan",
    "true",
    "a\0b",
    "2026-03-07",
    "2026-03-07T12:00:00",
    "2026-03-07T12:00:00Z",
    str(UUID(int=7)),
    [],
    [7],
    ["7", "cold"],
    [None],
    [None, 7],
    [7, "x"],
    [10**30, 7],
    {},
    {"a": 1},
]


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize(
    "name",
    [name for name in description_of(Shipment).fields if name in Shipment.__annotations__],
)
def test_every_value_is_answered_and_alike_by_a_database_and_in_memory(engine, name):
    database = fresh(engine, records.metadata)
    stored, held = _with_shipments(Repository(database)), _with_shipments(MemoryRepository())
    differences = []
    for operator in OPERATORS_BY_TYPE[description_of(Shipment).field(name).type]:
        for value in WRITTEN:
            given = [value, 8] if operator is Operator.BETWEEN else value
            answers = [asked(store, name, operator, given) for store in (stored, held)]
            if answers[0] != answers[1]:
                differences.append((operator.value, given, *answers))
    database.engine.dispose()

    assert differences == []


# --- what each value means ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "operator", "value"),
    [
        ("boxes", Operator.GT, None),
        ("boxes", Operator.EQ, [7]),
        ("boxes", Operator.EQ, "seven"),
        ("boxes", Operator.BETWEEN, [None, 8]),
        ("weight", Operator.LT, "nan"),
        ("price", Operator.LT, "nan"),
        ("due", Operator.GT, 7),
        ("due", Operator.EQ, True),
        ("sent_at", Operator.LT, {"a": 1}),
        ("token", Operator.EQ, 7),
        ("urgent", Operator.EQ, 7),
        ("code", Operator.EQ, "a\0b"),
        ("code", Operator.LIKE, None),
        ("tags", Operator.EQ, "cold"),
        ("tags", Operator.CONTAINS, ["cold"]),
    ],
)
def test_a_value_its_field_cannot_hold_is_dropped_and_said(store, name, operator, value):
    assert asked(store, name, operator, value) == (ALL, ["bad_value"])


@pytest.mark.parametrize("name", ["boxes", "barcode", "weight", "price"])
@pytest.mark.parametrize("value", [59_171_234_567, 10**30])
def test_a_number_no_record_could_hold_is_still_compared(store, name, value):
    answers = {
        operator: asked(store, name, operator, given)
        for operator, given in {
            Operator.EQ: value,
            Operator.NE: value,
            Operator.GT: value,
            Operator.LT: value,
            Operator.BETWEEN: [8, value],
        }.items()
    }

    assert answers == {
        Operator.EQ: ((), []),
        Operator.NE: (ALL, []),
        Operator.GT: ((), []),
        Operator.LT: (ALL, []),
        Operator.BETWEEN: (("b",) if name != "barcode" else ("a", "b"), []),
    }


@pytest.mark.parametrize("many", [1, 3000])
def test_a_list_with_a_number_no_record_could_hold_finds_the_others(store, many):
    members = [7, 10**30, *range(1000, 1000 + many)]

    assert asked(store, "boxes", Operator.IN, members) == (("a",), [])
    assert asked(store, "boxes", Operator.NOT_IN, members) == (("b", "c"), [])


@pytest.mark.parametrize(
    ("operator", "value", "found"),
    [
        (Operator.EQ, None, ("b",)),
        (Operator.NE, None, ("a", "c")),
        (Operator.IN, [None, 1], ("a",)),
        (Operator.IN, [None], ()),
        (Operator.NOT_IN, [None, 1], ("c",)),
        (Operator.NOT_IN, [None], ("a", "c")),
        (Operator.NOT_IN, [], ALL),
    ],
)
def test_nothing_asks_for_the_records_without_a_value(store, operator, value, found):
    assert asked(store, "floor", operator, value) == (found, [])


def test_the_group_of_the_records_without_a_value_opens(store):
    for name in ("note", "floor"):
        level = Criteria(grouping=Grouping(group_by=(GroupingLevel(field=name),)))
        for group in store.group_by_levels(Shipment, level):
            assert len(store.search(Shipment, group.criteria)) == group.count


def test_a_code_sent_as_a_number_is_read_as_its_text(store):
    assert asked(store, "code", Operator.EQ, 7) == (("a",), [])
    assert asked(store, "code", Operator.IN, [7, "eight"]) == (("a", "b"), [])
    assert asked(store, "tags", Operator.CONTAINS, 7) == (("a",), [])
    assert asked(store, "tags", Operator.EQ, [7, "cold"]) == (("a",), [])


def test_a_moment_with_no_zone_is_compared_in_utc(store):
    assert asked(store, "sent_at", Operator.EQ, "2026-03-07T12:00:00") == (("a",), [])
    assert asked(store, "sent_at", Operator.GT, "2026-03-07T11:59:00") == (("a",), [])
    assert asked(store, "sent_at", Operator.LT, "2026-03-07") == (("b", "c"), [])


# --- the groups ------------------------------------------------------------------------------------


def groups(store: Store, measured: Condition) -> list[Any]:
    """The groups of shipments by urgency that `measured` leaves."""
    grouping = Grouping(
        group_by=(GroupingLevel(field="urgent"),),
        measures={
            "total": Measure(function=MeasureFunction.SUM, field="price"),
            "average": Measure(function=MeasureFunction.AVG, field="boxes"),
            "last": Measure(function=MeasureFunction.MAX, field="due"),
        },
        where_measures=measured,
    )
    found = store.group_by_levels(Shipment, Criteria(grouping=grouping))
    return [(bool(one.value), one.count) for one in found]


@pytest.mark.parametrize(
    ("measure", "operator", "value"),
    [
        ("count", Operator.GT, "1"),
        ("count", Operator.IN, ["2", None]),
        ("total", Operator.EQ, "8.00"),
        ("average", Operator.LT, "2.75"),
        ("average", Operator.NE, 10**30),
        ("last", Operator.LTE, "2026-03-06"),
    ],
)
def test_a_filter_over_the_groups_reads_its_values_as_what_they_measure(
    store, measure, operator, value
):
    left = groups(store, Condition(field=measure, operator=operator, value=value))

    assert left == ([(False, 2), (True, 1)] if value == 10**30 else [(False, 2)])


@pytest.mark.parametrize(
    ("measure", "operator", "value"),
    [
        ("count", Operator.GT, "many"),
        ("count", Operator.GT, None),
        ("total", Operator.LT, [7]),
        ("total", Operator.LIKE, "8"),
        ("last", Operator.LTE, 7),
    ],
)
def test_a_filter_over_the_groups_that_cannot_be_read_is_refused(
    store, measure, operator, value
):
    """An answer of groups has nowhere to say what was left out."""
    with pytest.raises(data_exceptions.InvalidCriteria, match=f"answers '{measure}' as"):
        groups(store, Condition(field=measure, operator=operator, value=value))


# --- the text a person types ----------------------------------------------------------------------


class ResponseShipments(ResponsePaginatedQuery):
    shipments: list[Shipment]


class QueryFindShipments(LiteralSearch[Shipment, ResponseShipments]):
    pass


@pytest.fixture
def desk(store: Store) -> UseFramework:
    bus = UseFramework("shipping_desk", log_after_execution=False)
    bus.add_dependency("repository", store)

    @bus.feature([QueryFindShipments])
    class Shipments(EntityReads[Shipment]):
        pass

    return bus


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("7", ["a"]),
        ("59171234567", []),
        ("seven", []),
        ("7 seven", []),
        ("  ", ["c", "b", "a"]),
    ],
)
def test_a_word_no_searched_field_could_hold_finds_nothing(desk, store, text, found):
    """The shipments are found by how many boxes they have: no number is written «seven»."""
    page = {"pagination": {"limit": 20}, "count": "exact"}
    answered = desk(
        QueryFindShipments(text=text, criteria=Criteria(**page)), ResponseShipments
    )

    assert [one.id for one in answered.shipments] == found
    assert (answered.count, answered.dropped) == (Count(value=len(found), exact=True), [])
    assert [one.id for one in store.search(Shipment, matching(Shipment, text))] == found


class WithoutBoxes(FieldAccess):
    """Whoever delivers never reads how many boxes there are."""

    def unreadable(self, aggregate: type) -> frozenset[str]:
        return frozenset({"boxes"}) if aggregate is Shipment else frozenset()


def test_a_text_finds_nothing_when_its_reader_may_read_no_searched_field(desk):
    with FieldAccess.applied(WithoutBoxes()):
        typed = desk(QueryFindShipments(text="7"), ResponseShipments)
        blank = desk(QueryFindShipments(text=""), ResponseShipments)

    assert (len(typed.shipments), len(blank.shipments)) == (0, 3)


@dataclass(kw_only=True)
class ShipmentOfACustomer(Shipment):
    """A shipment looked up by its code, by its boxes or by the name of who receives it."""

    @classmethod
    def DEFAULT_LITERAL_SEARCH(cls) -> Criteria:
        return Criteria(
            selection=Any_(
                any=[
                    Condition(field="boxes", value=TEXT),
                    Condition(field="code", operator=Operator.LIKE, value=TEXT),
                    Through(
                        through="customer",
                        selection=Condition(field="name", operator=Operator.LIKE, value=TEXT),
                    ),
                ]
            )
        )


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("eight", ["b"]),
        ("7", ["a"]),
        ("ana", ["b", "a"]),
        ("ana 7", ["a"]),
        ("rojas eight", ["b"]),
        ("beatriz", []),
        ("", ["c", "b", "a"]),
    ],
)
def test_a_word_is_looked_up_in_every_field_that_could_hold_it_and_across_a_relation(
    store, text, found
):
    answered = store.search(Shipment, matching(ShipmentOfACustomer, text))

    assert [one.id for one in answered] == found
    assert list(answered.dropped) == []


class WithoutNames(FieldAccess):
    """Whoever loads the truck never reads who a customer is."""

    def unreadable(self, aggregate: type) -> frozenset[str]:
        return frozenset({"name"}) if aggregate is Customer else frozenset()


def test_a_word_is_never_looked_up_in_a_related_field_its_reader_may_not_read(store):
    template = ShipmentOfACustomer.DEFAULT_LITERAL_SEARCH()
    with FieldAccess.applied(WithoutNames()):
        readable, _ = readable_criteria(Shipment, template)

    for text, found in (("eight", ["b"]), ("ana", [])):
        criteria = literal_criteria(Shipment, readable, text)
        assert [one.id for one in store.search(Shipment, criteria)] == found
