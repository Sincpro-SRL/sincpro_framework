"""Define the model, get the analysis: a computed field, the part of a date, the groups with no
rows, and the folds a closed list adds — answered the same by a store in memory and by SQL.

Every case here runs twice, over the same rows. A memory store is what a project tests against
and SQL is what it runs on, so a number that differs between them is a bug in one of them and not
a difference of taste.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

import pytest
from sqlalchemy import Boolean, Column, DateTime, MetaData, Numeric, Text, event, select
from sqlalchemy.orm import registry

from sincpro_framework import UseFramework, exceptions
from sincpro_framework.data_layer.orm import map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.repository import Repository
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table.entity import (
    entity_table,
)
from sincpro_framework.data_layer.orm.sqlalchemy.services.model_introspection import (
    ModelIntrospection,
)
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Edit,
    EditAction,
    Entity,
    EntityEdits,
    ResponseEdit,
    computed,
)
from sincpro_framework.ddd import exceptions as ddd_exceptions
from sincpro_framework.ddd.criteria import (
    All,
    Condition,
    Criteria,
    Grain,
    Grouping,
    GroupingLevel,
    Measure,
    MeasureFunction,
    Operator,
    Pagination,
    Part,
    Sort,
)
from sincpro_framework.ddd.metamodel import description_of
from sincpro_framework.test_environment.unit.contracts.computed_fields import (
    ComputedFieldsContract,
)

from .engines import ENGINES, fresh


class State(StrEnum):
    OPEN = "open"
    PAID = "paid"
    OVERDUE = "overdue"


@dataclass
class Bill(Entity):
    owner: str = ""
    state: State = State.OPEN
    total: Decimal = Decimal("0")
    paid: Decimal = Decimal("0")
    posted_at: datetime = datetime(2026, 1, 1)
    settled: bool = False
    balance: Decimal = computed(
        sql=lambda t: t.total - t.paid,
        python=lambda self: self.total - self.paid,
        default=Decimal("0"),
    )


@dataclass
class Quote(Entity):
    """Its amount is unknown until somebody prices it: a group of them may have no number."""

    state: State = State.OPEN
    asked_at: datetime = datetime(2026, 1, 1)
    amount: Decimal | None = None


@dataclass
class SqlOnly(Entity):
    total: int = 0
    doubled: int = computed(sql=lambda t: t.total * 2, default=0)


@dataclass
class Broken(Entity):
    total: int = 0
    nonsense: int = computed(sql=lambda t: t.nope + 1, default=0)


analytics = registry(metadata=MetaData())
bill_table = entity_table(
    "bill",
    analytics.metadata,
    Column("owner", Text),
    Column("state", Text),
    Column("total", Numeric(12, 2)),
    Column("paid", Numeric(12, 2)),
    Column("posted_at", DateTime),
    Column("settled", Boolean),
)
quote_table = entity_table(
    "quote",
    analytics.metadata,
    Column("state", Text),
    Column("asked_at", DateTime),
    Column("amount", Numeric(12, 2)),
)
sql_only_table = entity_table("sql_only", analytics.metadata, Column("total", Text))
broken_table = entity_table("broken", analytics.metadata, Column("total", Text))
map_aggregates(analytics, {Bill: bill_table, Quote: quote_table})

ROWS = [
    ("ana", State.OPEN, 100, 40, datetime(2026, 1, 5, 9), False),
    ("ana", State.PAID, 50, 50, datetime(2026, 1, 20, 9), True),
    ("beto", State.OPEN, 10, 0, datetime(2026, 3, 14, 15), False),
    ("beto", State.PAID, 200, 200, datetime(2027, 3, 2, 15), True),
    ("caro", State.OPEN, 70, 20, datetime(2026, 8, 31, 23), False),
]


def bill(row: tuple) -> Bill:
    owner, state, total, paid, at, settled = row
    return Bill(
        owner=owner,
        state=state,
        total=Decimal(total),
        paid=Decimal(paid),
        posted_at=at,
        settled=settled,
    )


QUOTES = [
    (State.OPEN, datetime(2026, 1, 5), Decimal("10")),
    (State.OPEN, datetime(2026, 4, 5), Decimal("30")),
    (State.PAID, datetime(2026, 4, 9), Decimal("99")),
    (State.OVERDUE, datetime(2026, 4, 9), None),
]


@pytest.fixture(params=["memory", *ENGINES])
def quotes(request: pytest.FixtureRequest) -> Any:
    """The same quotes in a memory store and in every engine, one state with no amount at all."""
    store: Any = MemoryRepository()
    if request.param != "memory":
        store = Repository(fresh(request.param, analytics.metadata))
    with store.context() as repository:
        for state, asked_at, amount in QUOTES:
            repository.save(Quote(state=state, asked_at=asked_at, amount=amount))
    return store


@pytest.fixture(params=["memory", *ENGINES])
def bills(request: pytest.FixtureRequest) -> Any:
    """The same rows in a memory store and in every engine the suite has: SQLite always, and
    PostgreSQL when `SINCPRO_POSTGRES_URL` is given."""
    if request.param == "memory":
        store = MemoryRepository()
        for row in ROWS:
            store.save(bill(row))
        return store
    store = Repository(fresh(request.param, analytics.metadata))
    with store.context() as repository:
        for row in ROWS:
            repository.save(bill(row))
    return store


def grouped(
    store: Any, *levels: GroupingLevel, measures: dict | None = None, where: Any = None
) -> Any:
    return store.group_by_levels(
        Bill,
        Criteria(
            selection=where,
            grouping=Grouping(group_by=tuple(levels), measures=measures or {}),
        ),
    )


def counts(buckets: Any) -> dict:
    return {one.value: one.count for one in buckets}


# ── the model says what it can do ─────────────────────────────────────────────


def test_a_computed_field_says_so_and_is_read_only():
    for meta in (description_of(Bill), ModelIntrospection.describe(Bill)):
        field = meta.fields["balance"]

        assert (field.computed, field.readonly, field.groupable) == (True, True, True)
        assert meta.fields["total"].computed is False


def test_a_field_says_what_it_can_be_grouped_and_folded_by():
    fields = description_of(Bill).fields

    assert fields["owner"].groupable and fields["owner"].aggregates == (
        "min",
        "max",
        "count",
        "count_distinct",
    )
    assert fields["total"].aggregates[-1] == "median"
    assert fields["settled"].aggregates == ("bool_and", "bool_or", "count")
    assert fields["posted_at"].aggregates == ("min", "max", "count", "count_distinct")


def test_a_computed_field_is_not_an_argument_of_the_constructor():
    assert SqlOnly(total=2).doubled == 0  # not read from a store: the default it declared
    with pytest.raises(TypeError):
        Bill(balance=Decimal("1"))


# ── a computed field, in memory and in SQL ────────────────────────────────────


def test_a_computed_field_is_filtered_like_a_column(bills: Any):
    owing = Condition(field="balance", operator=Operator.GT, value=0)

    found = bills.search(Bill, Criteria(selection=owing))

    assert sorted(one.owner for one in found) == ["ana", "beto", "caro"]
    assert sorted(one.balance for one in found) == [
        Decimal("10"),
        Decimal("50"),
        Decimal("60"),
    ]


def test_a_computed_field_is_ordered_like_a_column(bills: Any):
    found = bills.search(Bill, Criteria(order=(Sort(field="balance", descending=True),)))

    assert [one.balance for one in found] == [Decimal(v) for v in (60, 50, 10, 0, 0)]


def test_a_computed_field_is_grouped_and_folded_like_a_column(bills: Any):
    buckets = grouped(
        bills,
        GroupingLevel(field="owner"),
        measures={"owing": Measure(function=MeasureFunction.SUM, field="balance")},
    )

    assert {one.value: one.measures["owing"] for one in buckets} == {
        "ana": Decimal("60"),
        "beto": Decimal("10"),
        "caro": Decimal("50"),
    }
    assert counts(grouped(bills, GroupingLevel(field="balance"))) == {
        Decimal("0"): 2,
        Decimal("10"): 1,
        Decimal("50"): 1,
        Decimal("60"): 1,
    }


def test_a_loaded_record_carries_the_value_the_store_computed(bills: Any):
    ana = bills.search(Bill, Criteria(selection=Condition(field="owner", value="caro")))

    assert [one.balance for one in ana] == [Decimal("50")]


class TestBalanceAgreesInSql(ComputedFieldsContract):
    entity = Bill

    def make_store(self) -> Any:
        store = Repository(fresh("sqlite://", analytics.metadata))
        with store.context() as repository:
            for row in ROWS:
                repository.save(bill(row))
        return store


def test_a_computed_field_is_never_written():
    store = Repository(fresh("sqlite://", analytics.metadata))
    with store.context() as repository:
        repository.save(bill(ROWS[0]))

    with store.database.engine.connect() as connection:
        columns = connection.execute(select(bill_table)).keys()

    assert "balance" not in set(columns)


def caro(store: Any) -> Bill:
    return store.search(
        Bill, Criteria(selection=Condition(field="owner", value="caro"))
    ).items[0]


def test_an_upsert_writes_the_columns_of_an_aggregate_with_a_computed_field(bills: Any):
    dora = bill(("dora", State.OPEN, 30, 5, datetime(2026, 2, 1, 9), False))

    done = bills.upsert(dora, on=("id",))

    assert done.written == 1
    assert bills.get(Bill, dora.id).balance == Decimal("25")


def test_an_upsert_overwrites_the_columns_it_names_and_the_store_computes_the_rest(
    bills: Any,
):
    held = caro(bills)

    bills.upsert(Bill(id=held.id, paid=Decimal("65")), on=("id",), update=("paid",))

    assert bills.get(Bill, held.id).balance == Decimal("5")


def test_an_upsert_cannot_name_a_computed_field_to_overwrite(bills: Any):
    with pytest.raises(exceptions.ProgrammingError, match="balance"):
        bills.upsert(caro(bills), on=("id",), update=("balance",))


def test_update_all_sets_a_column_a_computed_field_reads(bills: Any):
    owned = Criteria(selection=Condition(field="owner", value="caro"))

    assert bills.update_all(Bill, owned, {"paid": Decimal("70")}) == 1
    assert caro(bills).balance == Decimal("0")


def paid_by_its_save(unit: Any, held: Bill) -> None:
    held.paid = Decimal("70")
    unit.save(held)


def paid_by_criteria(unit: Any, held: Bill) -> None:
    unit.update_all(Bill, Criteria(), {"paid": Decimal("70")})


def paid_by_an_upsert(unit: Any, held: Bill) -> None:
    unit.upsert(Bill(id=held.id, paid=Decimal("70")), on=("id",), update=("paid",))


@pytest.mark.parametrize("pay", [paid_by_its_save, paid_by_criteria, paid_by_an_upsert])
def test_a_record_in_hand_says_what_is_computed_from_what_was_written(
    bills: Any, pay: Callable[[Any, Bill], None]
):
    with bills.context() as unit:
        held = caro(unit)
        assert held.balance == Decimal("50")
        pay(unit, held)
        assert (held.paid, held.balance) == (Decimal("70"), Decimal("0"))

    assert (held.paid, held.balance) == (Decimal("70"), Decimal("0"))


def test_what_is_computed_is_read_again_once_for_every_record_in_hand(engine_url: str):
    store = Repository(fresh(engine_url, analytics.metadata))
    store.save([bill(row) for row in ROWS])
    statements: list[str] = []

    with store.context() as unit:
        held = unit.fetch_all(Bill).items
        event.listen(
            store.database.engine,
            "before_cursor_execute",
            lambda *call: statements.append(call[2]),
        )
        unit.update_all(Bill, Criteria(), {"paid": Decimal("0")})
        assert [one.balance for one in held] == [one.total for one in held]

    assert [statement.split()[0] for statement in statements] == ["UPDATE", "SELECT"]


def test_update_all_refuses_a_computed_field_it_has_no_column_for(bills: Any):
    owned = Criteria(selection=Condition(field="owner", value="caro"))

    with pytest.raises(exceptions.ProgrammingError, match="balance"):
        bills.update_all(Bill, owned, {"balance": Decimal("1")})


def test_a_computed_field_over_a_column_the_table_lacks_is_refused_when_mapped():
    with pytest.raises(exceptions.ProgrammingError, match="Broken.nonsense.*does not have"):
        map_aggregates(registry(metadata=MetaData()), {Broken: broken_table})


def test_a_memory_store_refuses_a_field_it_has_no_python_for():
    store = MemoryRepository(SqlOnly(total=2))

    for criteria in (
        Criteria(selection=Condition(field="doubled", operator=Operator.GT, value=1)),
        Criteria(order=(Sort(field="doubled"),)),
        Criteria(grouping=Grouping(group_by=(GroupingLevel(field="doubled"),))),
    ):
        with pytest.raises(
            ddd_exceptions.InvalidCriteria, match="SqlOnly.doubled is computed in SQL"
        ):
            (
                store.search(SqlOnly, criteria)
                if not criteria.grouping.asked
                else (store.group_by_levels(SqlOnly, criteria))
            )


# ── the part of a date ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("part", "expected"),
    [
        (Part.YEAR, {2026: 4, 2027: 1}),
        (Part.QUARTER, {1: 4, 3: 1}),
        (Part.MONTH, {1: 2, 3: 2, 8: 1}),
        (Part.DAY_OF_WEEK, {1: 2, 2: 2, 6: 1}),
        (Part.DAY_OF_MONTH, {5: 1, 20: 1, 14: 1, 2: 1, 31: 1}),
        (Part.HOUR, {9: 2, 15: 2, 23: 1}),
    ],
)
def test_a_date_is_grouped_by_the_number_it_holds(bills: Any, part, expected):
    got = counts(grouped(bills, GroupingLevel(field="posted_at", part=part)))

    assert got == {key: value for key, value in expected.items() if value}


def test_a_part_is_a_number_whatever_the_year(bills: Any):
    march = counts(grouped(bills, GroupingLevel(field="posted_at", part=Part.MONTH)))[3]

    assert march == 2  # 2026-03-14 and 2027-03-02 are the same March


def test_the_weeks_are_iso_and_monday_is_one(bills: Any):
    weeks = counts(grouped(bills, GroupingLevel(field="posted_at", part=Part.ISO_WEEK)))
    days = counts(grouped(bills, GroupingLevel(field="posted_at", part=Part.DAY_OF_WEEK)))

    assert weeks[2] == 1  # 2026-01-05 is a Monday, the first day of ISO week 2
    assert days[1] == 2  # 2026-01-05 and 2026-08-31 are both Mondays
    assert 7 not in days


def test_a_part_cannot_be_opened_and_says_so(bills: Any):
    buckets = grouped(bills, GroupingLevel(field="posted_at", part=Part.MONTH))

    assert all(one.openable is False for one in buckets)
    assert all(one.criteria.selection is None for one in buckets)


def test_an_ordinary_group_can_be_opened(bills: Any):
    buckets = grouped(bills, GroupingLevel(field="owner"))

    assert all(one.openable for one in buckets)


def test_a_level_takes_a_grain_or_a_part_and_not_both():
    with pytest.raises(ddd_exceptions.InvalidCriteria, match="a grain.*or a part"):
        GroupingLevel(field="posted_at", grain=Grain.MONTH, part=Part.MONTH)
    with pytest.raises(ddd_exceptions.InvalidCriteria, match="not a part of a date"):
        GroupingLevel(field="posted_at", part="fortnight")  # type: ignore[arg-type]


def test_a_page_of_ids_per_group_is_refused_for_a_part(bills: Any):
    asked = Criteria(
        pagination=Pagination(limit=2),
        grouping=Grouping(group_by=(GroupingLevel(field="posted_at", part=Part.MONTH),)),
    )

    with pytest.raises(ddd_exceptions.InvalidCriteria, match="has no rows to page"):
        bills.group_by_levels(Bill, asked)


# ── the groups with no rows ───────────────────────────────────────────────────


def test_an_enum_lists_every_choice_even_the_ones_with_no_rows(bills: Any):
    got = counts(grouped(bills, GroupingLevel(field="state", fill=True)))

    assert got == {"open": 3, "overdue": 0, "paid": 2}


def test_the_groups_with_no_rows_are_counted_as_groups_too(bills: Any):
    """`count_groups` says how many groups a screen pages through; a filled level draws the
    choices with no rows as groups, so they count."""
    every_state = Criteria(
        grouping=Grouping(group_by=(GroupingLevel(field="state", fill=True),))
    )

    assert bills.count_groups(Bill, every_state) == 3


def test_a_boolean_lists_both_values(bills: Any):
    only_open = Condition(field="state", value="open")

    got = counts(grouped(bills, GroupingLevel(field="settled", fill=True), where=only_open))

    assert got == {False: 3, True: 0}


def test_a_part_lists_every_number_it_can_be(bills: Any):
    got = grouped(bills, GroupingLevel(field="posted_at", part=Part.MONTH, fill=True))

    assert [one.value for one in got] == list(range(1, 13))
    assert [one.count for one in got] == [2, 0, 2, 0, 0, 0, 0, 1, 0, 0, 0, 0]


def test_an_empty_group_folds_to_nothing_and_a_count_to_zero(bills: Any):
    buckets = grouped(
        bills,
        GroupingLevel(field="state", fill=True),
        measures={
            "owing": Measure(function=MeasureFunction.SUM, field="balance"),
            "owners": Measure(function=MeasureFunction.COUNT_DISTINCT, field="owner"),
        },
    )

    empty = next(one for one in buckets if one.value == "overdue")

    assert empty.measures == {"owing": None, "owners": 0}


def test_a_filled_level_is_listed_under_every_parent(bills: Any):
    buckets = grouped(
        bills, GroupingLevel(field="owner"), GroupingLevel(field="state", fill=True)
    )

    assert {one.value: [(g.value, g.count) for g in one.groups] for one in buckets} == {
        "ana": [("open", 1), ("paid", 1), ("overdue", 0)],
        "beto": [("open", 1), ("paid", 1), ("overdue", 0)],
        "caro": [("open", 1), ("paid", 0), ("overdue", 0)],
    }


def test_a_level_with_nothing_to_list_cannot_be_filled(bills: Any):
    with pytest.raises(ddd_exceptions.InvalidCriteria, match="cannot be filled"):
        grouped(bills, GroupingLevel(field="owner", fill=True))


def test_a_filled_level_cannot_be_filtered_or_paged_by_its_groups(bills: Any):
    having = Grouping(
        group_by=(GroupingLevel(field="state", fill=True),),
        where_measures=Condition(field="count", operator=Operator.GT, value=0),
    )

    with pytest.raises(ddd_exceptions.InvalidCriteria, match="is filled"):
        bills.group_by_levels(Bill, Criteria(grouping=having))


def test_a_date_grain_is_filled_between_the_bounds_the_filter_gives():
    store = Repository(fresh("sqlite://", analytics.metadata))
    with store.context() as repository:
        for row in ROWS:
            repository.save(bill(row))
    quarter = All(
        all=[
            Condition(field="posted_at", operator=Operator.GTE, value=datetime(2026, 1, 1)),
            Condition(field="posted_at", operator=Operator.LT, value=datetime(2026, 5, 1)),
        ]
    )

    got = counts(
        grouped(
            store,
            GroupingLevel(field="posted_at", grain=Grain.MONTH, fill=True),
            where=quarter,
        )
    )

    assert got == {"2026-01": 2, "2026-02": 0, "2026-03": 1, "2026-04": 0}


def test_a_date_grain_with_no_bounds_cannot_be_filled():
    store = Repository(fresh("sqlite://", analytics.metadata))

    with pytest.raises(
        ddd_exceptions.InvalidCriteria, match="needs the filter to bound it at both ends"
    ):
        grouped(store, GroupingLevel(field="posted_at", grain=Grain.MONTH, fill=True))


# ── the order of the groups ───────────────────────────────────────────────────


def in_the_order_of(store: Any, order: str, level: GroupingLevel, where: Any = None) -> Any:
    """The groups of quotes, each with what its amounts add up to, in `order`."""
    total = Measure(function=MeasureFunction.SUM, field="amount")
    grouping = Grouping(group_by=(level,), measures={"total": total}, order=Sort.parse(order))
    return store.group_by_levels(Quote, Criteria(selection=where, grouping=grouping))


def test_a_measure_over_no_value_has_no_number_and_a_count_is_zero(quotes: Any):
    """A sum of nothing is not 0 in SQL: a Feature that adds to it would pass over the memory
    store and fail on the database."""
    unpriced = Criteria(selection=Condition(field="state", value="overdue"))
    nobody = Criteria(selection=Condition(field="state", value="absent"))

    for criteria in (unpriced, nobody):
        assert quotes.measures(
            Quote,
            criteria,
            total=("sum", "amount"),
            average=("avg", "amount"),
            greatest=("max", "amount"),
            priced=("count", "amount"),
        ) == {"total": None, "average": None, "greatest": None, "priced": 0}


@pytest.mark.parametrize(
    ("order", "expected"),
    [
        ("total", ["overdue", "open", "paid"]),
        ("-total", ["paid", "open", "overdue"]),
        ("-count,total", ["open", "overdue", "paid"]),
    ],
)
def test_a_group_with_no_number_is_placed_as_a_null_is(quotes: Any, order, expected):
    """First ascending and last descending, on every engine: left to itself PostgreSQL opens
    «the greatest first» with the group that has none."""
    got = in_the_order_of(quotes, order, GroupingLevel(field="state"))

    assert [one.value for one in got] == expected


@pytest.mark.parametrize(
    ("order", "expected"),
    [("asked_at", list(range(1, 13))), ("-asked_at", list(range(12, 0, -1)))],
)
def test_a_filled_axis_stays_in_order_when_its_own_order_is_asked(
    quotes: Any, order, expected
):
    """The months with no quote are in their place, not after the ones that have them."""
    every_month = GroupingLevel(field="asked_at", part=Part.MONTH, fill=True)

    got = in_the_order_of(quotes, order, every_month)

    assert [one.value for one in got] == expected


@pytest.mark.parametrize("order", ["count", "-count", "total", "-total"])
def test_a_filled_group_follows_the_others_when_a_number_orders_them(bills: Any, order):
    """It has no number to be placed by."""
    total = Measure(function=MeasureFunction.SUM, field="total")
    grouping = Grouping(
        group_by=(GroupingLevel(field="state", fill=True),),
        measures={"total": total},
        order=Sort.parse(order),
    )

    got = bills.group_by_levels(Bill, Criteria(grouping=grouping))

    assert [one.count for one in got][-1] == 0
    assert got[-1].value == "overdue"
    assert {one.value for one in got[:-1]} == {"open", "paid"}


@pytest.mark.parametrize(
    ("order", "expected"),
    [
        ("asked_at", ["2026-01", "2026-02", "2026-03", "2026-04"]),
        ("-asked_at", ["2026-04", "2026-03", "2026-02", "2026-01"]),
        ("-total", ["2026-04", "2026-01", "2026-02", "2026-03"]),
    ],
)
def test_the_months_of_a_range_are_filled_in_the_order_asked(order, expected):
    store = Repository(fresh("sqlite://", analytics.metadata))
    with store.context() as repository:
        for state, asked_at, amount in QUOTES:
            repository.save(Quote(state=state, asked_at=asked_at, amount=amount))
    first_months = Condition(
        field="asked_at",
        operator=Operator.BETWEEN,
        value=[datetime(2026, 1, 1), datetime(2026, 4, 30)],
    )

    got = in_the_order_of(
        store,
        order,
        GroupingLevel(field="asked_at", grain=Grain.MONTH, fill=True),
        where=first_months,
    )

    assert [one.value for one in got] == expected


# ── the folds a closed list adds ──────────────────────────────────────────────


def test_all_or_any_of_a_boolean(bills: Any):
    got = {
        one.value: one.measures
        for one in grouped(
            bills,
            GroupingLevel(field="owner"),
            measures={
                "all_settled": Measure(function=MeasureFunction.BOOL_AND, field="settled"),
                "any_settled": Measure(function=MeasureFunction.BOOL_OR, field="settled"),
            },
        )
    }

    assert got == {
        "ana": {"all_settled": False, "any_settled": True},
        "beto": {"all_settled": False, "any_settled": True},
        "caro": {"all_settled": False, "any_settled": False},
    }


def test_a_boolean_fold_is_refused_for_anything_that_is_not_a_boolean(bills: Any):
    with pytest.raises(
        ddd_exceptions.InvalidCriteria, match="'bool_and' does not fold 'total'"
    ):
        grouped(
            bills,
            GroupingLevel(field="owner"),
            measures={"x": Measure(function=MeasureFunction.BOOL_AND, field="total")},
        )


def test_the_median_is_the_half_percentile_and_needs_no_argument():
    assert Measure(function=MeasureFunction.MEDIAN, field="total").argument is None
    with pytest.raises(ddd_exceptions.InvalidCriteria, match="takes no argument"):
        Measure(function=MeasureFunction.MEDIAN, field="total", argument=0.5)


def test_the_median_is_answered_in_memory_and_refused_where_sql_has_no_percentile():
    memory = MemoryRepository(*(bill(row) for row in ROWS))
    median = {"mid": Measure(function=MeasureFunction.MEDIAN, field="total")}

    assert grouped(memory, GroupingLevel(field="owner"), measures=median)[0].measures == {
        "mid": 75.0
    }

    sqlite = Repository(fresh("sqlite://", analytics.metadata))
    with pytest.raises(ddd_exceptions.InvalidCriteria, match="does not compute percentiles"):
        grouped(sqlite, GroupingLevel(field="owner"), measures=median)


def test_numbers_are_ordered_as_numbers_in_memory_as_in_sql(bills: Any):
    ordered = [
        one.value
        for one in grouped(bills, GroupingLevel(field="posted_at", part=Part.DAY_OF_MONTH))
    ]

    assert ordered == sorted(ordered)


# ── the dialects this suite has no server for are compiled ────────────────────


@pytest.mark.parametrize(
    ("dialect", "part", "expected"),
    [
        ("postgresql", Part.MONTH, "EXTRACT(month FROM CAST(bill.posted_at AS TIMESTAMP"),
        ("postgresql", Part.DAY_OF_WEEK, "isodow"),
        ("postgresql", Part.ISO_WEEK, "EXTRACT(week FROM"),
        ("duckdb", Part.QUARTER, "date_part('quarter'"),
        ("duckdb", Part.DAY_OF_WEEK, "date_part('isodow'"),
        ("sqlite", Part.DAY_OF_WEEK, "strftime('%w'"),
    ],
)
def test_a_part_is_written_in_the_words_of_each_dialect(dialect, part, expected):
    from sqlalchemy.dialects import postgresql, sqlite

    from sincpro_framework.data_layer.orm.sqlalchemy.services.field_paths import (
        GroupingColumn,
        Joins,
    )

    column = GroupingColumn.of(
        Joins(Bill), GroupingLevel(field="posted_at", part=part), dialect, UTC
    ).key
    engine_dialect = {"postgresql": postgresql.dialect(), "sqlite": sqlite.dialect()}.get(
        dialect, postgresql.dialect()
    )
    rendered = str(
        column.compile(dialect=engine_dialect, compile_kwargs={"literal_binds": True})
    )

    assert expected in rendered


def test_a_dialect_with_no_part_translation_is_refused_naming_how_to_add_one():
    from sincpro_framework.data_layer.orm.sqlalchemy.services.field_paths import (
        GroupingColumn,
        Joins,
    )

    with pytest.raises(exceptions.ProgrammingError, match="register_part_translator"):
        GroupingColumn.of(
            Joins(Bill), GroupingLevel(field="posted_at", part=Part.MONTH), "oracle", UTC
        ).key


def test_the_boolean_folds_use_the_native_function_where_there_is_one():
    from sqlalchemy.dialects import postgresql

    from sincpro_framework.data_layer.orm.sqlalchemy.services.aggregation import (
        measure_columns,
    )

    folds = {"all": Measure(function=MeasureFunction.BOOL_AND, field="settled")}

    on_postgres = measure_columns(
        Bill, ModelIntrospection.describe(Bill), folds, "postgresql"
    )[0]
    on_sqlite = measure_columns(Bill, ModelIntrospection.describe(Bill), folds, "sqlite")[0]

    assert "bool_and(" in str(on_postgres.compile(dialect=postgresql.dialect()))
    assert "min(" in str(on_sqlite.compile(dialect=postgresql.dialect())).lower()


# ── what a computed field does around a save and a page ───────────────────────


def test_a_page_ordered_by_a_computed_field_continues_where_it_ended(bills: Any):
    ordered = Criteria(
        order=(Sort(field="balance", descending=True),), pagination=Pagination(limit=2)
    )

    first = bills.search(Bill, ordered)
    second = bills.search(Bill, ordered.resuming_from(first.cursor))

    assert [one.balance for one in first] == [Decimal("60"), Decimal("50")]
    assert [one.balance for one in second] == [Decimal("10"), Decimal("0")]


def test_a_record_read_with_its_computed_field_can_be_changed_and_saved_again():
    store = Repository(fresh("sqlite://", analytics.metadata))
    with store.context() as repository:
        repository.save(bill(ROWS[0]))
    with store.context() as repository:
        read = repository.search(Bill, Criteria()).first()
        assert read is not None and read.balance == Decimal("60")
        read.paid = Decimal("100")
        repository.save(read)

    again = store.search(Bill, Criteria()).first()

    assert again is not None and again.balance == Decimal("0")


# ── a computed field after its unit of work closed (#272) ─────────────────────


def test_a_new_record_answers_its_computed_field_once_its_unit_of_work_closed(engine_url):
    store = Repository(fresh(engine_url, analytics.metadata))
    with store.context() as repository:
        inside = bill(ROWS[0])
        repository.save(inside)
    alone = bill(ROWS[4])
    store.save(alone)

    assert (inside.balance, alone.balance) == (Decimal("60"), Decimal("50"))


def test_an_edited_record_answers_its_computed_field_once_saved(engine_url):
    store = Repository(fresh(engine_url, analytics.metadata))
    store.save(bill(ROWS[0]))
    with store.context() as repository:
        read = repository.search(Bill, Criteria()).first()
        assert read is not None
        read.paid = Decimal("90")
        repository.save(read)

    assert read.balance == Decimal("10")


def test_what_waits_for_the_commit_reads_the_computed_field_of_what_was_saved(engine_url):
    """An `after_commit` callback runs where the session can no longer run a statement."""
    store = Repository(fresh(engine_url, analytics.metadata))
    told: list[Decimal] = []
    with store.context() as repository:
        new = bill(ROWS[0])
        repository.save(new)
        repository.after_commit(lambda: told.append(new.balance))

    assert told == [Decimal("60")]


class ResponseEditBill(ResponseEdit):
    bill: Bill


class CommandEditBill(Edit[Bill, ResponseEditBill]):
    pass


def test_an_edit_answers_the_record_it_saved_with_its_computed_field(engine_url):
    bus = UseFramework("bills-edit", log_after_execution=False)
    bus.add_dependency("repository", Repository(fresh(engine_url, analytics.metadata)))

    @bus.feature(CommandEditBill)
    class BillForms(EntityEdits[Bill]):
        pass

    created = bus(
        CommandEditBill(values={"total": "100", "paid": "40"}, action=EditAction.SAVE),
        ResponseEditBill,
    )
    edited = bus(
        CommandEditBill(
            id=created.bill.id,
            values={"total": "100", "paid": "70"},
            changed=["paid"],
            origin_version=created.bill.version,
            action=EditAction.SAVE,
        ),
        ResponseEditBill,
    )

    assert (created.bill.balance, edited.bill.balance) == (Decimal("60"), Decimal("30"))


# ── a SQLite that predates strftime's ISO formats ─────────────────────────────


def test_the_iso_week_and_weekday_use_nothing_newer_than_sqlite_has_always_had():
    """`%V`, `%G` and `%u` came with SQLite 3.46 (May 2024); a Python built on an older library
    answers NULL for them. The week is computed from the Thursday of its week instead."""
    from sqlalchemy.dialects import sqlite

    from sincpro_framework.data_layer.orm.sqlalchemy.services.field_paths import (
        GroupingColumn,
        Joins,
    )

    for level in (
        GroupingLevel(field="posted_at", part=Part.ISO_WEEK),
        GroupingLevel(field="posted_at", part=Part.DAY_OF_WEEK),
        GroupingLevel(field="posted_at", grain=Grain.WEEK),
    ):
        rendered = str(
            GroupingColumn.of(Joins(Bill), level, "sqlite", UTC).key.compile(
                dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True}
            )
        )

        assert not any(newer in rendered for newer in ("%V", "%G", "%u")), rendered


def test_the_iso_week_and_weekday_agree_with_python_on_every_day_of_fifty_years():
    from datetime import date, timedelta

    from sqlalchemy import Column, DateTime, MetaData, Table, create_engine, insert

    from sincpro_framework.data_layer.orm.sqlalchemy.services.sql_translator import (
        _sqlite_grain,
        _sqlite_part,
    )

    days = [date(1990, 1, 1) + timedelta(days=n) for n in range(18_628)]
    table = Table("days", MetaData(), Column("posted_at", DateTime))
    engine = create_engine("sqlite://")
    table.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(
            insert(table), [{"posted_at": datetime(d.year, d.month, d.day, 13)} for d in days]
        )
        weeks = connection.execute(
            select(
                table.c.posted_at,
                _sqlite_part(table.c.posted_at, "iso_week"),
                _sqlite_part(table.c.posted_at, "day_of_week"),
                _sqlite_grain(table.c.posted_at, "week"),
            )
        ).all()

    wrong = [
        row
        for row in weeks
        if (row[1], row[2], row[3])
        != (
            row[0].isocalendar()[1],
            row[0].isoweekday(),
            f"{row[0].isocalendar()[0]}-W{row[0].isocalendar()[1]:02d}",
        )
    ]

    assert wrong == []


def test_the_median_is_the_same_number_in_memory_and_where_the_engine_has_percentiles(
    bills: Any,
):
    if isinstance(bills, Repository) and bills.database.engine.dialect.name == "sqlite":
        pytest.skip("SQLite has no percentile: it refuses by name, which is tested above")

    got = {
        one.value: one.measures["mid"]
        for one in grouped(
            bills,
            GroupingLevel(field="owner"),
            measures={"mid": Measure(function=MeasureFunction.MEDIAN, field="total")},
        )
    }

    assert {owner: float(value) for owner, value in got.items()} == {
        "ana": 75.0,
        "beto": 105.0,
        "caro": 70.0,
    }
