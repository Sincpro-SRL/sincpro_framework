"""Grouping by a field of another record — `customer`, `customer.country` — and dates on the
caller's clock.

Orders grouped by their customer's country, the way an ERP list groups them: every group with its
count, its display, and the criteria that opens it. The one promise every test here leans on is the
first: **opening a group selects exactly the rows it counted** — for the empty group too, which
holds the order with no customer as much as the customer with no country.

    Bolivia   ana (2 orders), dani (1 order) — archived, and still reached through `customer`
    Chile     beto (1 order)
    —         caro, who has no country (1), an order with no customer (1)
"""

from collections.abc import Callable, Generator
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

import pytest
from sqlalchemy import Column, Date, DateTime, ForeignKey, Integer, Text, event
from sqlalchemy.orm import registry

from sincpro_framework.context import ContextKey
from sincpro_framework.context.entrypoint.facade import carrying
from sincpro_framework.data_layer import exceptions as data_exceptions
from sincpro_framework.data_layer.orm import Repository, map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import (
    archive_columns,
    entity_table,
)
from sincpro_framework.data_layer.repositories.memory_repository import MemoryRepository
from sincpro_framework.ddd import exceptions as ddd_exceptions
from sincpro_framework.ddd.criteria import (
    Bucket,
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
from sincpro_framework.ddd.entity import ArchivableMixin, Entity
from sincpro_framework.ddd.money import Money
from sincpro_framework.ddd.repositories.data_filters import DataFilter, DataFilters

from .engines import ENGINES, fresh

LA_PAZ = "America/La_Paz"


@dataclass
class Country(Entity):
    name: str = ""


@dataclass
class Customer(ArchivableMixin, Entity):
    name: str = ""
    country_id: str | None = None
    country: Country | None = None


@dataclass
class Line(Entity):
    order_id: str = ""
    qty: int = 0


@dataclass
class Order(Entity):
    number: str = ""
    total: int = 0
    placed_at: datetime = datetime(2026, 1, 1)
    due_on: date | None = None
    price: Money | None = None
    customer_id: str | None = None
    customer: Customer | None = None
    lines: list[Line] = field(default_factory=list)


tables = registry()
map_aggregates(
    tables,
    {
        Country: entity_table(
            "gp_country", tables.metadata, Column("name", Text, nullable=False)
        ),
        Customer: entity_table(
            "gp_customer",
            tables.metadata,
            *archive_columns(),
            Column("name", Text, nullable=False),
            Column("country_id", Text, ForeignKey("gp_country.id")),
        ),
        Order: entity_table(
            "gp_order",
            tables.metadata,
            Column("number", Text, nullable=False),
            Column("total", Integer, nullable=False),
            Column("placed_at", DateTime, nullable=False),
            Column("due_on", Date),
            Column("price", Text),
            Column("customer_id", Text, ForeignKey("gp_customer.id")),
        ),
        Line: entity_table(
            "gp_line",
            tables.metadata,
            Column("order_id", Text, ForeignKey("gp_order.id"), nullable=False),
            Column("qty", Integer, nullable=False),
        ),
    },
)


@pytest.fixture(params=ENGINES)
def store(request) -> Repository:
    """Three countries, four customers — one archived, one with no country — and six orders."""
    repository = Repository(fresh(request.param, tables.metadata))
    bolivia, chile, peru = (
        Country(name="Bolivia"),
        Country(name="Chile"),
        Country(name="Peru"),
    )
    ana = Customer(name="ana", country_id=bolivia.id)
    beto = Customer(name="beto", country_id=chile.id)
    caro = Customer(name="caro")
    dani = Customer(name="dani", country_id=bolivia.id, archived_at=datetime(2026, 6, 1))
    repository.save([bolivia, chile, peru])
    repository.save([ana, beto, caro, dani])
    repository.save(
        [
            # 02:00 UTC on 1 December is 22:00 on 30 November in La Paz.
            Order(
                number="o1", total=10, customer_id=ana.id, placed_at=datetime(2026, 12, 1, 2)
            ),
            Order(
                number="o2", total=20, customer_id=ana.id, placed_at=datetime(2026, 12, 15)
            ),
            Order(
                number="o3", total=30, customer_id=beto.id, placed_at=datetime(2026, 11, 10)
            ),
            Order(
                number="o4", total=40, customer_id=caro.id, placed_at=datetime(2026, 11, 20)
            ),
            Order(
                number="o5",
                total=50,
                placed_at=datetime(2026, 12, 20),
                due_on=date(2026, 12, 31),
            ),
            Order(
                number="o6", total=70, customer_id=dani.id, placed_at=datetime(2026, 12, 21)
            ),
        ]
    )
    return repository


def grouped(store: Repository, *levels: str, **grouping: Any) -> list[Bucket]:
    return store.group_by_levels(
        Order,
        Criteria(
            grouping=Grouping(
                group_by=tuple(GroupingLevel(field=one) for one in levels), **grouping
            )
        ),
    )


def opened(store: Repository, bucket: Bucket) -> int:
    """How many orders opening the group selects."""
    page = store.search(Order, bucket.criteria.model_copy(update={"count": "exact"}))
    assert page.count is not None
    return page.count.value


def every_bucket(buckets: list[Bucket]) -> Generator[Bucket]:
    for one in buckets:
        yield one
        yield from every_bucket(one.groups)


@pytest.fixture
def statements(store: Repository) -> Callable[[], Any]:
    """The SQL a block runs."""

    class Recording:
        def __enter__(self) -> list[str]:
            self.ran: list[str] = []
            event.listen(store.database.engine, "before_cursor_execute", self._record)
            return self.ran

        def _record(self, connection, cursor, statement, parameters, context, many) -> None:
            self.ran.append(statement)

        def __exit__(self, *_: Any) -> None:
            event.remove(store.database.engine, "before_cursor_execute", self._record)

    return Recording


# ── a path across relations ─────────────────────────────────────────────────────────────────


def test_a_path_groups_by_the_field_of_the_record_it_reaches(store):
    by_country = grouped(store, "customer.country")

    assert [(one.display, one.count) for one in by_country] == [
        ("Bolivia", 3),
        ("Chile", 1),
        (None, 2),
    ]
    assert by_country[-1].value is None


def test_opening_a_group_selects_exactly_what_it_counted_the_empty_one_too(store):
    """**The promise of a group.** The empty group of a path holds the order with no customer
    and the customer with no country — two different reasons — and its criteria has to select
    both and nothing else; the archived customer's order is in its country's group."""
    for one in every_bucket(grouped(store, "customer.country", "customer.name")):
        assert opened(store, one) == one.count, one.field


def test_a_relation_groups_by_the_key_it_holds_and_names_the_record(store):
    """Grouped by `customer`, an order is in its customer's group by the key it holds — dani is
    archived, and still her order's customer — and the group is named by the customer's display,
    in that order, the empty group last."""
    by_customer = grouped(store, "customer")

    assert [(one.display, one.count) for one in by_customer] == [
        ("ana", 2),
        ("beto", 1),
        ("caro", 1),
        ("dani", 1),
        (None, 1),
    ]
    assert all(opened(store, one) == one.count for one in by_customer)


def test_levels_that_cross_the_same_relation_share_one_join(store, statements):
    with statements() as ran:
        grouped(store, "customer.country", "customer.name")

    deepest = ran[-1]
    assert deepest.count("JOIN gp_customer AS gp_order__customer ") == 1
    assert "LEFT OUTER JOIN" in deepest and " JOIN gp_customer AS" in deepest


def test_a_measure_orders_the_groups_of_a_path_and_a_page_cuts_them(store):
    biggest_first = grouped(
        store,
        "customer.country",
        measures={"total": Measure(function=MeasureFunction.SUM, field="total")},
        order=[Sort(field="total", descending=True)],
        pagination=Pagination(limit=2),
    )

    assert [(one.display, one.measures["total"]) for one in biggest_first] == [
        ("Bolivia", 100),
        (None, 90),
    ]


def test_a_path_counts_its_groups_for_a_page(store):
    first = Criteria(
        grouping=Grouping(
            group_by=(GroupingLevel(field="customer.country"),),
            pagination=Pagination(limit=1),
        )
    )

    assert store.count_groups(Order, first) == 3


def test_a_record_the_caller_may_not_read_names_no_group(store):
    """A data filter hides Chile. Beto may be read, and he holds Chile's key: his order is still
    in that group, counted and openable — but the group has no display, because the name of a
    country the caller may not read never reaches the answer."""

    class NoChile(DataFilter):
        name = "no_chile"

        def criteria(self, aggregate):
            if aggregate is Country:
                return Criteria(
                    selection=Condition(field="name", operator=Operator.NE, value="Chile")
                )
            return None

    with DataFilters.applied(NoChile()):
        by_country = grouped(store, "customer.country")

        assert [(one.display, one.count) for one in by_country] == [
            ("Bolivia", 3),
            (None, 1),
            (None, 2),
        ]
        assert by_country[1].value is not None and by_country[2].value is None
        assert all(opened(store, one) == one.count for one in by_country)


def test_the_order_of_a_customer_the_caller_may_not_read_is_in_the_empty_group(store):
    """Beto may not be read, so nothing tells the country of his order: it is in the empty group,
    with the order of nobody and the one of a customer with no country — and opening that group
    brings the three, as opening Chile's would have told whose the order is."""

    class NoBeto(DataFilter):
        name = "no_beto"

        def criteria(self, aggregate):
            if aggregate is Customer:
                return Criteria(
                    selection=Condition(field="name", operator=Operator.NE, value="beto")
                )
            return None

    with DataFilters.applied(NoBeto()):
        by_country = grouped(store, "customer.country")

        assert [(one.display, one.count) for one in by_country] == [("Bolivia", 3), (None, 3)]
        assert [opened(store, one) for one in by_country] == [3, 3]


# ── what a path refuses ─────────────────────────────────────────────────────────────────────


def test_a_to_many_relation_is_never_crossed(store):
    with pytest.raises(data_exceptions.InvalidCriteria, match="Order.lines is a to-many"):
        grouped(store, "lines.qty")


def test_a_step_that_is_no_relation_is_refused_by_name(store):
    with pytest.raises(
        data_exceptions.InvalidCriteria, match="Order.number is not a relation"
    ):
        grouped(store, "number.length")


def test_a_field_the_record_reached_does_not_have_is_refused(store):
    with pytest.raises(ddd_exceptions.InvalidCriteria, match="'nope': no such field"):
        grouped(store, "customer.nope")


def test_a_path_with_an_empty_step_is_not_a_path():
    with pytest.raises(ddd_exceptions.InvalidCriteria, match="not a path of fields"):
        GroupingLevel(field="customer..country")


def test_the_memory_store_refuses_a_path_instead_of_guessing_it():
    with pytest.raises(data_exceptions.ProgrammingError, match="across a relation"):
        MemoryRepository().group_by_levels(
            Order, Criteria(grouping=Grouping(group_by=(GroupingLevel(field="customer"),)))
        )


def test_money_is_never_summed_across_currencies(store):
    """A `Money` holds its currency with its amount: its type folds nothing, so a sum over it is
    refused instead of adding bolivianos to dollars."""
    with pytest.raises(ddd_exceptions.InvalidCriteria, match="'sum' does not fold 'price'"):
        grouped(
            store,
            "number",
            measures={"x": Measure(function=MeasureFunction.SUM, field="price")},
        )


# ── dates on the caller's clock ─────────────────────────────────────────────────────────────


def by_month(store: Repository) -> dict[str, int]:
    return {
        one.value: one.count
        for one in store.group_by_levels(
            Order,
            Criteria(
                grouping=Grouping(
                    group_by=(GroupingLevel(field="placed_at", grain=Grain.MONTH),)
                )
            ),
        )
    }


def test_a_month_is_the_callers_month(store):
    """o1 was placed at 02:00 UTC on 1 December: December on a UTC clock, November in La Paz."""
    assert by_month(store) == {"2026-11": 2, "2026-12": 4}

    with carrying({ContextKey.TIMEZONE: LA_PAZ}):
        assert by_month(store) == {"2026-11": 3, "2026-12": 3}


def test_a_month_of_the_callers_clock_opens_its_own_rows(store):
    with carrying({ContextKey.TIMEZONE: LA_PAZ}):
        months = store.group_by_levels(
            Order,
            Criteria(
                grouping=Grouping(
                    group_by=(GroupingLevel(field="placed_at", grain=Grain.MONTH),)
                )
            ),
        )
        november = next(one for one in months if one.value == "2026-11")

        assert opened(store, november) == november.count == 3


def test_an_hour_is_the_callers_hour(store):
    with carrying({ContextKey.TIMEZONE: LA_PAZ}):
        hours = store.group_by_levels(
            Order,
            Criteria(
                selection=Condition(field="number", value="o1"),
                grouping=Grouping(
                    group_by=(GroupingLevel(field="placed_at", part=Part.HOUR),)
                ),
            ),
        )

    assert [one.value for one in hours] == [22]


def test_a_date_with_no_value_is_its_own_group_and_opens(store):
    """Five orders have no due date: their group is the empty one, and its criteria selects
    them — a grain never reads «None» as a month."""
    due = store.group_by_levels(
        Order,
        Criteria(
            grouping=Grouping(group_by=(GroupingLevel(field="due_on", grain=Grain.MONTH),))
        ),
    )

    assert [(one.value, one.count) for one in due] == [("2026-12", 1), (None, 5)]
    assert all(opened(store, one) == one.count for one in due)


def test_a_month_of_a_date_field_opens_by_days(store):
    """A `date` is the same day everywhere: its month opens as two days, not two instants, and
    the zone of the call never moves it."""
    with carrying({ContextKey.TIMEZONE: LA_PAZ}):
        december = store.group_by_levels(
            Order,
            Criteria(
                grouping=Grouping(
                    group_by=(GroupingLevel(field="due_on", grain=Grain.MONTH),)
                )
            ),
        )[0]

        assert december.criteria.expression is not None
        assert {one.value for one in december.criteria.expression.conditions()} == {
            "2026-12-01",
            "2027-01-01",
        }
        assert opened(store, december) == 1


@dataclass
class Visit(Entity):
    at: datetime = datetime(2026, 1, 1)


def test_the_memory_store_takes_a_part_on_the_callers_clock_too():
    memory = MemoryRepository()
    memory.save(Visit(at=datetime(2026, 12, 1, 2)))
    hourly = Criteria(
        grouping=Grouping(group_by=(GroupingLevel(field="at", part=Part.HOUR),))
    )

    with carrying({ContextKey.TIMEZONE: LA_PAZ}):
        assert [one.value for one in memory.group_by_levels(Visit, hourly)] == [22]
    assert [one.value for one in memory.group_by_levels(Visit, hourly)] == [2]


# ── the empty group's place ─────────────────────────────────────────────────────────────────


def test_the_empty_group_is_last_ascending_and_first_descending_on_every_engine(store):
    ascending = grouped(store, "customer_id")
    descending = grouped(
        store, "customer_id", order=[Sort(field="customer_id", descending=True)]
    )

    assert ascending[-1].value is None
    assert descending[0].value is None
