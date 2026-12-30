"""The same question has one answer, asked of records in memory or of a database.

A Feature is tested on `MemoryRepository` and deployed on a database, so where the two differ a test
passes and a screen fails. First, the differences that were found, each by its name. Then questions
nobody wrote: filters, orders and groupings put together at random over every type of field, from a
fixed seed — a run that fails, fails again. A relation is the database's alone, so nothing here
asks for one.
"""

import random
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

import pytest
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Enum,
    Float,
    Integer,
    Numeric,
    Text,
    event,
    func,
)
from sqlalchemy.dialects import mysql, postgresql, sqlite
from sqlalchemy.engine.interfaces import CacheStats
from sqlalchemy.orm import registry

from sincpro_framework import exceptions
from sincpro_framework.context import use_context
from sincpro_framework.data_layer.orm import JsonText, TypedJson, map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.repository import Repository
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.data_layer.orm.sqlalchemy.services.sql_translator import clause_over
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Entity
from sincpro_framework.ddd import exceptions as ddd_exceptions
from sincpro_framework.ddd.criteria import (
    All,
    Any_,
    Bucket,
    Condition,
    Criteria,
    Expression,
    FromContext,
    Grain,
    Grouping,
    GroupingLevel,
    Measure,
    MeasureFunction,
    Not,
    Now,
    Offset,
    Operator,
    Pagination,
    Part,
    Sort,
    Today,
)
from sincpro_framework.ddd.entity.entity_collection import Count
from sincpro_framework.ddd.metamodel import description_of
from sincpro_framework.ddd.repositories.data_filters import DataFilter, DataFilters

from .engines import ENGINES, fresh


class Priority(StrEnum):
    LOW = "low"
    HIGH = "high"
    URGENT = "urgent"


@dataclass(kw_only=True)
class Ticket(Entity):
    """A field of every type a question may be about, and every one of them may be empty."""

    subject: str | None = None
    priority: Priority | None = None
    amount: Decimal | None = None
    visits: int | None = None
    distance: float | None = None
    settled: bool | None = None
    due: date | None = None
    opened_at: datetime | None = None
    labels: list[str] | None = field(default_factory=list)
    channels: list[str] | None = field(default_factory=list)


support = registry()
ticket_table = entity_table(
    "ticket",
    support.metadata,
    Column("subject", Text),
    Column("priority", Enum(Priority, native_enum=False)),
    Column("amount", Numeric(12, 2)),
    Column("visits", Integer),
    Column("distance", Float),
    Column("settled", Boolean),
    Column("due", Date),
    Column("opened_at", DateTime),
    Column("labels", TypedJson(list[str])),  # jsonb on PostgreSQL
    Column("channels", JsonText),  # text on every engine
)
map_aggregates(support, {Ticket: ticket_table})

LISTS = [None, [], ["a"], ["a", "b"], ["c", "ñ"], ["A"], ['say "a"', "b\\c"], ["50%", "a_b"]]
VALUES: dict[str, list[Any]] = {
    "subject": [
        None,
        "",
        "ana",
        "Ana",
        "ANA ",
        "béto",
        "beto",
        "b%to",
        "Ñandú",
        "a\\b",
        "10",
        "9",
    ],
    "priority": [None, *Priority],
    "amount": [None, *map(Decimal, ("0", "-5.50", "10", "10.00", "99.99", "100.00", "1000"))],
    "visits": [None, 0, 1, 2, 3, 10, -4],
    "distance": [None, 0.0, 0.5, 1.25, -2.0],
    "settled": [None, True, False],
    "due": [None, date(2026, 1, 1), date(2026, 1, 31), date(2026, 12, 31), date(2027, 3, 1)],
    "opened_at": [
        None,
        datetime(2026, 1, 1),
        datetime(2026, 1, 31, 23, 59),
        datetime(2026, 12, 31, 23, 30),
        datetime(2027, 3, 1, 3),
    ],
    "labels": LISTS,
    "channels": LISTS,
}


def holding(store: Any, tickets: list[dict[str, Any]]) -> Any:
    with store.context() as repository:
        for one in tickets:
            repository.save(Ticket(**one))
    return store


@pytest.fixture(params=["memory", *ENGINES])
def store(request):
    """An empty repository of each kind: in memory, and over each engine."""
    if request.param == "memory":
        return MemoryRepository()
    return Repository(fresh(request.param, support.metadata))


# ------------------------------------------------------------------ the differences, by name


def test_the_values_of_a_choice_come_as_they_are_declared(store):
    """Low, high, urgent: how much each one matters, and not their letters."""
    kept = [None, Priority.HIGH, Priority.URGENT, Priority.LOW]
    holding(store, [{"id": f"t{at}", "priority": one} for at, one in enumerate(kept)])

    groups = store.group_by_levels(Ticket, Criteria(grouping=BY_PRIORITY))

    declared = ["low", "high", "urgent", None]
    assert [one.value for one in groups] == declared
    assert store.distinct(Ticket, "priority") == declared
    assert [one["priority"] for one in store.group_by(Ticket, ["priority"])] == declared


def test_the_choices_nobody_has_take_their_place_among_the_others(store):
    holding(store, [{"id": "t0", "priority": Priority.URGENT}, {"id": "t1"}])
    every_one = Grouping(group_by=(GroupingLevel(field="priority", fill=True),))

    groups = store.group_by_levels(Ticket, Criteria(grouping=every_one))

    assert [(one.value, one.count) for one in groups] == [
        ("low", 0),
        ("high", 0),
        ("urgent", 1),
        (None, 1),
    ]


def test_a_page_ordered_by_a_boolean_goes_on_to_the_next(store):
    holding(
        store, [{"id": f"t{at}", "settled": [True, False, None][at % 3]} for at in range(9)]
    )

    walked = [
        one.id for page in pages(store, Criteria(order=Sort.parse("settled"))) for one in page
    ]

    assert walked == ["t2", "t5", "t8", "t1", "t4", "t7", "t0", "t3", "t6"]


BY_PRIORITY = Grouping(group_by=(GroupingLevel(field="priority"),))


@pytest.mark.parametrize(
    "asked",
    [
        pytest.param({}, id="no page"),
        pytest.param({"pagination": Pagination(limit=2)}, id="a page of two"),
        pytest.param({"pagination": Pagination(limit=0)}, id="a page of none"),
        pytest.param(
            {"pagination": Pagination(limit=2, strategy=Offset(rows=4))}, id="past an offset"
        ),
        pytest.param({"grouping": BY_PRIORITY}, id="its groups"),
        pytest.param(
            {"grouping": BY_PRIORITY, "pagination": Pagination(limit=1)},
            id="the first of each group",
        ),
    ],
)
def test_a_whole_read_is_whole_whatever_page_its_criteria_asks_for(store, asked):
    """`fetch_all` of the criteria a screen sent: a total over it is of every match."""
    holding(
        store,
        [
            {"id": f"t{at}", "visits": at, "priority": list(Priority)[at % 3]}
            for at in range(9)
        ],
    )
    some = Criteria(
        selection=Condition(field="visits", operator=Operator.LT, value=8),
        order=Sort.parse("-visits"),
        **asked,
    )

    whole = store.fetch_all(Ticket, some)

    assert [one.visits for one in whole] == [7, 6, 5, 4, 3, 2, 1, 0]
    assert whole.count == Count(value=8, exact=True) and whole.cursor is None


@pytest.mark.parametrize("name", ["amount", "visits", "settled"])
@pytest.mark.parametrize("cut", [{"grain": "month"}, {"part": "month"}])
def test_a_field_that_holds_no_date_is_cut_to_no_month(store, name, cut):
    """SQLite read the amount 99.99 as a day of the year 4713 before Christ, and answered it."""
    holding(store, [{"id": "t1", "amount": Decimal("99.99"), "visits": 3, "settled": True}])
    by_month = Grouping(group_by=(GroupingLevel(field=name, **cut),))

    with pytest.raises(ddd_exceptions.InvalidCriteria, match=f"'{name}' holds .*no date"):
        store.group_by_levels(Ticket, Criteria(grouping=by_month))


def test_a_date_written_as_text_is_cut_as_the_date_it_writes(store):
    """It names no instant: the clock of whoever asks does not move it."""
    holding(store, [{"id": "t1", "subject": "2026-12-01T02:00:00"}, {"id": "t2"}])
    by_month = Grouping(group_by=(GroupingLevel(field="subject", grain=Grain.MONTH),))

    with use_context().scoped({"timezone": "America/La_Paz"}):
        months = store.group_by_levels(Ticket, Criteria(grouping=by_month))

    assert [(one.value, one.count) for one in months] == [("2026-12", 1), (None, 1)]


def test_a_whole_read_does_not_start_where_a_page_ended(store):
    holding(store, [{"id": f"t{at}"} for at in range(5)])
    page = store.search(Ticket, Criteria(pagination=Pagination(limit=2)))

    assert len(store.fetch_all(Ticket, Criteria().resuming_from(page.cursor))) == 5


@pytest.mark.parametrize("list_field", ["labels", "channels"])
@pytest.mark.parametrize("member", ["ñ", "diseño gráfico", 'say "a"', "b\\c", "50%", "a_b"])
def test_a_member_of_a_list_is_found_by_its_text(store, list_field, member):
    """However JSON writes it: an accent and a quote are escaped by some columns and not by others,
    and `%` and `_` are the text itself."""
    holding(
        store,
        [
            {"id": "holds", list_field: ["x", member]},
            {"id": "other", list_field: ["axb", "50x"]},
        ],
    )

    def found(operator: Operator) -> list[str]:
        asked = Condition(field=list_field, operator=operator, value=member)
        return store.search(Ticket, Criteria(selection=asked)).ids

    assert found(Operator.CONTAINS) == ["holds"]
    assert found(Operator.NOT_CONTAINS) == ["other"]


@pytest.mark.parametrize("list_field", ["labels", "channels"])
def test_a_member_in_another_case_is_another_member(store, list_field):
    holding(
        store, [{"id": "upper", list_field: ["Raw"]}, {"id": "lower", list_field: ["raw"]}]
    )
    asked = Condition(field=list_field, operator=Operator.CONTAINS, value="raw")

    assert store.search(Ticket, Criteria(selection=asked)).ids == ["lower"]


def test_what_does_not_hold_a_member_can_be_negated(store):
    """Three records and one member: held, not held, and no list at all."""
    holding(
        store,
        [
            {"id": "held", "labels": ["a"]},
            {"id": "other", "labels": ["b"]},
            {"id": "none", "labels": None},
        ],
    )
    without = Condition(field="labels", operator=Operator.NOT_CONTAINS, value="a")

    assert store.search(Ticket, Criteria(selection=without)).ids == ["other"]
    assert store.search(Ticket, Criteria(selection=Not(negate=without))).ids == [
        "none",
        "held",
    ]


def test_a_group_left_out_takes_the_groups_under_it_along(store):
    """Two of `low` in all, one in each `settled`: a group of one answers «fewer than two» by itself,
    and there is no `low` to show it under."""
    holding(
        store,
        [
            {"id": "t1", "priority": Priority.LOW, "settled": True},
            {"id": "t2", "priority": Priority.LOW, "settled": False},
            {"id": "t3", "priority": Priority.HIGH, "settled": True},
        ],
    )
    grouping = Grouping(
        group_by=(GroupingLevel(field="priority"), GroupingLevel(field="settled")),
        where_measures=Condition(field="count", operator=Operator.LT, value=2),
    )

    [high] = store.group_by_levels(Ticket, Criteria(grouping=grouping))

    assert (high.value, [one.value for one in high.groups]) == ("high", [True])


def test_the_values_of_a_field_come_in_its_own_order_and_the_empty_one_last(store):
    holding(
        store, [{"id": f"t{at}", "visits": n} for at, n in enumerate((10, None, 9, 2, 10))]
    )

    assert store.distinct(Ticket, "visits") == [2, 9, 10, None]
    assert store.group_by(Ticket, ["visits"]) == [
        {"visits": 2, "count": 1},
        {"visits": 9, "count": 1},
        {"visits": 10, "count": 2},
        {"visits": None, "count": 1},
    ]


def test_the_median_of_an_amount_is_not_rounded_to_its_column(store):
    if not store.capabilities.percentiles:
        pytest.skip("SQLite computes no percentile")
    holding(
        store,
        [{"id": f"t{at}", "amount": Decimal(n)} for at, n in enumerate(("49.99", "50"))],
    )

    assert store.measures(Ticket, middle=("median", "amount")) == {
        "middle": Decimal("49.995")
    }


@pytest.mark.parametrize(
    ("asked", "within", "outside"),
    [
        pytest.param(
            Condition(field="subject", value=FromContext(key="mine")),
            {"subject": None},
            {"subject": "beto"},
            id="of nobody: the context holds none",
        ),
        pytest.param(
            Condition(field="opened_at", operator=Operator.GTE, value=Today()),
            {"opened_at": datetime(2120, 1, 1)},
            {"opened_at": datetime(2020, 1, 1)},
            id="from today on, over instants",
        ),
        pytest.param(
            Condition(field="due", operator=Operator.GTE, value=Now()),
            {"due": date(2120, 1, 1)},
            {"due": date(2020, 1, 1)},
            id="from now on, over days",
        ),
    ],
)
def test_a_rule_read_when_it_is_used_judges_a_write_as_it_judges_a_read(
    store, asked, within, outside
):
    class OfWhoeverAsks(DataFilter):
        name = "whoever asks"

        def criteria(self, aggregate):
            return Criteria(selection=asked)

    holding(store, [{"id": "within", **within}, {"id": "outside", **outside}])

    with use_context().scoped({"mine": None}), DataFilters.applied(OfWhoeverAsks()):
        assert store.search(Ticket, Criteria()).ids == ["within"]
        store.save(Ticket(id="another", **within))
        with pytest.raises(exceptions.ProgrammingError, match="outside the data filter"):
            store.save(Ticket(id="refused", **outside))


# ------------------------------------------------------------------ how it is written


def clause_of(criteria: Criteria, dialect: Any) -> str:
    written = Repository(fresh("sqlite://", support.metadata)).statement(Ticket, criteria)
    return str(written.compile(dialect=dialect)).split("WHERE ")[1].split(" ORDER BY")[0]


def test_each_engine_looks_for_a_member_in_its_own_words():
    """`@>` is the one a GIN index serves; `instr` tells «Raw» from «raw», which SQLite's `LIKE`
    does not; any other engine reads the JSON by a pattern."""
    member = Criteria(
        selection=Condition(field="labels", operator=Operator.CONTAINS, value="a")
    )

    assert clause_of(member, postgresql.dialect()).startswith("(ticket.labels @> CAST(")
    assert clause_of(member, sqlite.dialect()).startswith(
        "(instr(CAST(ticket.labels AS TEXT),"
    )
    assert clause_of(member, mysql.dialect()).startswith("(CAST(ticket.labels AS CHAR) LIKE ")

    of_no_type = clause_over(
        lambda _name: func.labels_of(ticket_table.c.id), member.selection
    )
    assert of_no_type is not None
    written = str(of_no_type.compile(dialect=postgresql.dialect()))
    assert written.startswith("(CAST(labels_of(ticket.id) AS TEXT) LIKE ")


@pytest.mark.parametrize(
    ("field_name", "operator", "first", "second"),
    [
        ("subject", Operator.LIKE, "ana", "beto"),
        ("subject", Operator.STARTS_WITH, "an", "be"),
        ("labels", Operator.CONTAINS, "a", "b"),
        ("channels", Operator.NOT_CONTAINS, "a", "b"),
    ],
)
def test_a_search_is_compiled_once_whatever_is_looked_for(
    engine_url, field_name, operator, first, second
):
    """Compiling is most of what a small read costs. The second text is answered by the statement
    the first one compiled, and with its own answer."""
    database = fresh(engine_url, support.metadata)
    repository = holding(
        Repository(database),
        [
            {"id": "ana", "subject": "Ana", "labels": ["a"], "channels": ["b"]},
            {"id": "beto", "subject": "Beto", "labels": ["b"], "channels": ["a"]},
        ],
    )
    compiled: list[CacheStats] = []
    event.listen(
        database.engine,
        "after_cursor_execute",
        lambda *arguments: compiled.append(arguments[4].cache_hit),
    )

    def found(text: str) -> list[str]:
        asked = Condition(field=field_name, operator=operator, value=text)
        return repository.search(Ticket, Criteria(selection=asked)).ids

    assert (found(first), found(second)) == (["ana"], ["beto"])
    assert compiled == [CacheStats.CACHE_MISS, CacheStats.CACHE_HIT]


# ------------------------------------------------------------------ questions nobody wrote


def pages(repository: Any, criteria: Criteria, size: int = 4) -> Iterator[Any]:
    """Every page of an answer, each asked with the cursor of the one before."""
    asked = criteria.model_copy(update={"pagination": Pagination(limit=size)})
    page = repository.search(Ticket, asked)
    yield page
    while page.cursor is not None:
        page = repository.search(Ticket, asked.resuming_from(page.cursor))
        yield page


def readable(value: Any) -> Any:
    """A number by its amount: an average is a `Decimal` on one engine and a float on another."""
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        return round(float(value), 6)
    return value


def tree_of(buckets: list[Bucket]) -> list[Any]:
    return [
        (
            readable(one.value),
            one.count,
            {name: readable(value) for name, value in one.measures.items()},
            one.ids,
            tree_of(one.groups),
        )
        for one in buckets
    ]


class Questions:
    """Criteria put together at random, asking each field only what its definition says it
    answers."""

    def __init__(self, seed: int, percentiles: bool) -> None:
        self.random = random.Random(seed)
        self.fields = {
            name: described
            for name, described in description_of(Ticket).fields.items()
            if name in VALUES
        }
        self.refused = {MeasureFunction.PERCENTILE} | (
            set() if percentiles else {MeasureFunction.MEDIAN}
        )

    def some_field(self, what: str) -> str:
        """One of the fields that are `sortable`, `groupable` or have `aggregates`."""
        return self.random.choice(
            [name for name, described in self.fields.items() if getattr(described, what)]
        )

    def value(self, name: str, operator: Operator) -> Any:
        held = [one for one in VALUES[name] if one is not None]
        if operator is Operator.IS_NULL:
            return self.random.random() < 0.5
        if operator in (Operator.CONTAINS, Operator.NOT_CONTAINS):
            return self.random.choice(
                ["a", "b", "ñ", "A", 'say "a"', "b\\c", "50%", "a_b", "axb"]
            )
        if operator in (Operator.LIKE, Operator.STARTS_WITH):
            return self.random.choice(["a", "AN", "b", "%", "n", "10", "\\", "to", " ", "é"])
        if operator in (Operator.IN, Operator.NOT_IN):
            return self.random.choices(held, k=self.random.randint(0, 3))
        if operator is Operator.BETWEEN:
            return self.random.choices(held, k=2)
        return self.random.choice(held)

    def filter(self, depth: int = 0) -> Expression:
        kind = self.random.random()
        if depth == 3 or kind < 0.5:
            name = self.some_field("ops")
            operator = self.random.choice(self.fields[name].ops)
            return Condition(field=name, operator=operator, value=self.value(name, operator))
        if kind < 0.6:
            return Not(negate=self.filter(depth + 1))
        parts = [self.filter(depth + 1) for _ in range(self.random.randint(1, 3))]
        return All(all=parts) if kind < 0.8 else Any_(any=parts)

    def order(self, names: list[str]) -> tuple[Sort, ...]:
        chosen = self.random.sample(names, self.random.randint(0, min(2, len(names))))
        return tuple(
            Sort(field=name, descending=self.random.random() < 0.5) for name in chosen
        )

    def measure(self) -> Measure:
        name = self.some_field("aggregates")
        functions = [one for one in self.fields[name].aggregates if one not in self.refused]
        return Measure(function=self.random.choice(functions), field=name)

    def level(self, name: str) -> GroupingLevel:
        if name in ("due", "opened_at") and self.random.random() < 0.8:
            if self.random.random() < 0.5:
                return GroupingLevel(field=name, grain=self.random.choice(list(Grain)))
            return GroupingLevel(field=name, part=self.random.choice(list(Part)))
        return GroupingLevel(
            field=name, fill=name in ("priority", "settled") and self.random.random() < 0.3
        )

    def grouping(self) -> Grouping:
        names = list({self.some_field("groupable") for _ in range(2)})
        levels = tuple(self.level(name) for name in names)
        measures = {
            f"measure_{at}": self.measure() for at in range(self.random.randint(0, 2))
        }
        whole = any(level.fill for level in levels)  # neither filtered nor paged
        left_out = page = None
        if not whole and self.random.random() < 0.3:
            operator = self.random.choice([Operator.GT, Operator.LTE, Operator.EQ])
            left_out = Condition(
                field="count", operator=operator, value=self.random.randint(1, 4)
            )
        if not whole and self.random.random() < 0.3:
            skipped = Offset(rows=self.random.randint(0, 3))
            page = Pagination(limit=self.random.randint(1, 3), strategy=skipped)
        return Grouping(
            group_by=levels,
            measures=measures,
            order=self.order(["count", *measures, *names]),
            where_measures=left_out,
            pagination=page,
        )


@pytest.fixture(params=range(4))
def asked_of_both(request, engine_url) -> tuple[Questions, Any, Any]:
    """Questions from one seed, and the forty tickets of that seed in memory and in a database."""
    chance = random.Random(request.param)
    tickets = [
        {"id": f"{at:02d}", **{name: chance.choice(held) for name, held in VALUES.items()}}
        for at in range(40)
    ]
    database = Repository(fresh(engine_url, support.metadata))
    questions = Questions(request.param, percentiles=database.capabilities.percentiles)
    return questions, holding(MemoryRepository(), tickets), holding(database, tickets)


def test_the_pages_of_any_filter_in_any_order(asked_of_both):
    questions, memory, database = asked_of_both
    sortable = [name for name, one in questions.fields.items() if one.sortable]

    for _ in range(40):
        asked = Criteria(selection=questions.filter(), order=questions.order(sortable))
        size = questions.random.randint(1, 12)
        in_memory = [page.ids for page in pages(memory, asked, size)]

        assert [page.ids for page in pages(database, asked, size)] == in_memory, asked
        assert database.count(Ticket, asked) == memory.count(Ticket, asked), asked


def test_the_groups_of_any_filter_on_any_clock(asked_of_both):
    questions, memory, database = asked_of_both
    sortable = [name for name, one in questions.fields.items() if one.sortable]

    for _ in range(40):
        asked = Criteria(
            selection=questions.filter(),
            grouping=questions.grouping(),
            order=questions.order(sortable),
        )
        rows_of_each = Pagination(limit=questions.random.randint(1, 3))
        with_rows = asked.model_copy(update={"pagination": rows_of_each})
        clock = questions.random.choice(["UTC", "America/La_Paz", "Asia/Tokyo"])
        with use_context().scoped({"timezone": clock}):
            if all(level.part is None for level in asked.grouping.group_by):
                asked = with_rows
            in_memory = tree_of(memory.group_by_levels(Ticket, asked))
            first_rows = memory.search(Ticket, with_rows)

            assert tree_of(database.group_by_levels(Ticket, asked)) == in_memory, asked
            answered = database.search(Ticket, with_rows)
            assert (answered.ids, answered.count) == (first_rows.ids, first_rows.count), asked


def test_the_values_and_the_measures_of_any_filter(asked_of_both):
    questions, memory, database = asked_of_both

    for _ in range(40):
        asked = Criteria(selection=questions.filter())
        by = questions.some_field("groupable")
        measure = questions.measure()

        assert database.distinct(Ticket, by, asked) == memory.distinct(
            Ticket, by, asked
        ), asked
        assert database.group_by(Ticket, [by], asked) == memory.group_by(Ticket, [by], asked)
        assert readable(
            database.measures(Ticket, asked, answer=measure)["answer"]
        ) == readable(memory.measures(Ticket, asked, answer=measure)["answer"]), (
            asked,
            measure,
        )
