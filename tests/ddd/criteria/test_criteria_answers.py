"""What a criteria answers over a model, written once and answered alike by every engine.

`criteria-parity.json` holds what a filter keeps. A reading asks for more: an order, a page and the
cursor to the next one, what a specification brings, what is dropped and why, groups with their
measures. `criteria-answers.json` holds those: a model as its contract publishes it, its records as
they travel, and each question with its answer as a wire writes it. Three engines answer the file:

    MemoryRepository                                      here
    the SQL one, on SQLite and on PostgreSQL              tests/data_layer/orm/test_criteria_answers_sql.py
    `@sincpro/criteria`, over records in the browser      its own suite, with a copy of the file

A question is added here once and the three are held to it. Regenerating is `make
criteria-contract`, and the file is committed: a file written at test time proves only that the
code agrees with itself.
"""

import json
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from pathlib import Path
from typing import Any

import pytest

from sincpro_framework.context import use_context
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Criteria, Entity, Sort
from sincpro_framework.ddd.entity.entity import json_serializer
from sincpro_framework.ddd.metamodel import contract_of
from sincpro_framework.ddd.query import ResponsePaginatedQuery

ANSWERS = Path(__file__).resolve().parent / "criteria-answers.json"

ABOUT = (
    "What a criteria answers over a model: its contract, its records as they travel, and each "
    "question with its answers as a wire writes them — one per page, each asked with the cursor "
    "of the one before. `timezone` and `since` are what the context of the caller holds. A "
    "measure is the same number however it is written: an average has as many places as its "
    "engine gives it. Written by tests/ddd/criteria/test_criteria_answers.py. Do not edit by hand."
)


class State(StrEnum):
    DRAFT = "draft"
    OPEN = "open"
    PAID = "paid"
    VOID = "void"


@dataclass(kw_only=True)
class Invoice(Entity):
    """A field of every type a reading orders, splits or folds, and every one may be empty."""

    number: str = ""
    customer: str | None = None
    state: State | None = None
    items: int | None = None
    total: Decimal | None = None
    settled: bool | None = None
    due: date | None = None
    issued_at: datetime | None = None

    @classmethod
    def DEFAULT_ORDER(cls) -> tuple[Sort, ...]:
        return (Sort(field="number"),)


class ResponseInvoices(ResponsePaginatedQuery):
    invoices: list[Invoice]


CREATED = datetime(2026, 1, 1, tzinfo=UTC)

INVOICES: list[dict[str, Any]] = [
    {
        "number": "001",
        "customer": "acme",
        "state": State.OPEN,
        "items": 3,
        "total": Decimal("10.00"),
        "settled": True,
        "due": date(2026, 1, 31),
        "issued_at": datetime(2026, 1, 10, tzinfo=UTC),
    },
    {
        "number": "002",
        "customer": "borealis",
        "state": State.OPEN,
        "items": 12,
        "total": Decimal("9.50"),
        "settled": False,
        "due": date(2026, 1, 11),
        "issued_at": datetime(2026, 2, 1, 2, tzinfo=UTC),  # 31 January in La Paz
    },
    {
        "number": "003",
        "customer": "acme",
        "state": State.PAID,
        "items": 0,
        "total": Decimal("100.10"),
        "settled": False,
        "due": date(2026, 3, 1),
        "issued_at": datetime(2026, 3, 1, tzinfo=UTC),
    },
    {"number": "004", "state": State.VOID},
    {
        "number": "005",
        "customer": "cumbre",
        "state": State.PAID,
        "items": 9,
        "total": Decimal("0.10"),
        "settled": True,
        "due": date(2025, 12, 31),
        "issued_at": datetime(2025, 12, 31, 23, 30, tzinfo=UTC),  # 1 January in Tokyo
    },
    {
        "number": "006",
        "customer": "borealis",
        "items": 9,
        "total": Decimal("0.20"),
        "due": date(2026, 1, 10),
        "issued_at": datetime(2026, 1, 10, 12, 30, tzinfo=UTC),
    },
    {
        "number": "007",
        "customer": "acme",
        "state": State.OPEN,
        "items": 100,
        "total": Decimal("9.50"),
        "settled": True,
        "due": date(2026, 1, 9),
        "issued_at": datetime(2026, 1, 9, 12, 30, tzinfo=UTC),
    },
]


def invoices() -> list[Invoice]:
    return [Invoice(id=f"i{one['number']}", created_at=CREATED, **one) for one in INVOICES]


def when(field: str, operator: str, value: Any) -> dict[str, Any]:
    return {"field": field, "operator": operator, "value": value}


def ordered(*fields: str, limit: int = 3) -> dict[str, Any]:
    order = [{"field": one.lstrip("-"), "descending": one.startswith("-")} for one in fields]
    return {"order": order, "pagination": {"limit": limit}}


def grouped(*levels: str | dict[str, Any], **grouping: Any) -> dict[str, Any]:
    group_by = [{"field": one} if isinstance(one, str) else one for one in levels]
    return {"grouping": {"group_by": group_by, **grouping}}


def folded(function: str, field: str, **argument: float) -> dict[str, Any]:
    return {"function": function, "field": field, **argument}


def by_measure(name: str, descending: bool = False) -> list[dict[str, Any]]:
    return [{"field": name, "descending": descending}]


PAGES: dict[str, dict[str, Any]] = {
    "no order asked: the model's own": {},
    "a text, the empty ones first ascending": ordered("customer"),
    "a text, the empty ones last descending": ordered("-customer"),
    "decimals are ordered as numbers": ordered("total"),
    "decimals descending, and a tie goes by the identity": ordered("-total", limit=2),
    "a boolean: empty, false, true": ordered("settled", limit=2),
    "days": ordered("-due"),
    "instants": ordered("issued_at"),
    "two fields, each its own way": ordered("state", "-items", limit=2),
    "rows skipped by counting": {
        "pagination": {"limit": 3, "strategy": {"rows": 2}},
    },
    "a page of no rows still counts": {"pagination": {"limit": 0}},
    "nobody counts": {"count": "none", "pagination": {"limit": 2}},
    "a filter, an order and a page": {
        "selection": when("total", ">=", "9.5"),
        **ordered("-issued_at", limit=2),
    },
}
"""Orders and pages, each walked to its end."""

FILTERS: dict[str, dict[str, Any]] = {
    "= null: the records without a value": when("customer", "=", None),
    "!= null: the records with one": when("customer", "!=", None),
    "a null in a list is no member of it": when("customer", "in", [None, "cumbre"]),
    "not in: a null in the list leaves out nobody else": when(
        "customer", "not in", [None, "acme"]
    ),
    "not in a list of nothing but null: the records with a value": when(
        "customer", "not in", [None]
    ),
    "not in an empty list: everybody, the empty ones too": when("customer", "not in", []),
    "in one value alone is a list of one": when("customer", "in", "cumbre"),
    "a decimal written with other zeros": when("total", "=", "9.500"),
    "a decimal between two texts": when("total", "between", ["9.5", "10"]),
    "an instant with its offset": when("issued_at", "=", "2026-01-09T20:00:00-04:00"),
    "an instant with its milliseconds": when("issued_at", "=", "2026-01-10T00:00:00.000Z"),
    "an instant with no zone is UTC": when("issued_at", "=", "2026-01-10T00:00:00"),
    "a day over instants is its midnight, in UTC": when("issued_at", ">=", "2026-02-01"),
    "every other instant": when("issued_at", "!=", "2026-01-10T00:00:00+00:00"),
    "a number asked as text": when("items", ">", "9"),
    "a text asked as a number": when("number", "in", [7, "007"]),
    "a boolean asked as a word": when("settled", "=", "yes"),
    "one and zero are a boolean": when("settled", "=", 0),
    "a choice the field has not": when("state", "=", "lost"),
}
"""Values read by the type of their field, whoever wrote them."""

DROPPED: dict[str, dict[str, Any]] = {
    "an unknown field": when("gone", "=", 1),
    "an operator the field does not take": when("settled", ">", True),
    "a text that is no number": when("items", "=", "many"),
    "a decimal is no whole number": when("items", "=", "10.0"),
    "a boolean is no text": when("customer", "=", True),
    "a list is no value": when("total", "=", ["10.00"]),
    "nothing is not more than anything": when("total", ">", None),
    "between takes two bounds": when("total", "between", ["1"]),
    "an instant is no day": when("due", "=", "2026-01-31T00:00:00Z"),
    "what is left of an all": {
        "all": [when("gone", "=", 1), when("customer", "=", "acme")],
    },
    "what is left of a not": {"negate": when("items", "<", "few")},
}
"""Conditions the model cannot answer: left out, and told."""

SPECIFICATIONS: dict[str, dict[str, Any]] = {
    "a reference: the identity and what it shows": {"specification": {}},
    "the fields it names, and the identity": {"specification": {"total": {}, "due": {}}},
}

CLOCKS: dict[str, dict[str, Any]] = {
    "since a day the context names, on the clock of the caller": {
        "timezone": "America/La_Paz",
        "since": "2026-02-01",
        "selection": when(
            "issued_at", ">=", {"$": "context", "key": "since", "start_of": "day"}
        ),
    },
    "since the month of that day, over days": {
        "timezone": "America/La_Paz",
        "since": "2026-01-20",
        "selection": when("due", ">=", {"$": "context", "key": "since", "start_of": "month"}),
    },
}
"""Days read when the filter runs: a midnight of the caller over instants, a day over days."""

GROUPS: dict[str, dict[str, Any]] = {
    "by a text, the empty one last": grouped("customer"),
    "by a decimal, as numbers": grouped("total"),
    "by a number, descending": grouped("items", order=by_measure("items", True)),
    "by a boolean": grouped("settled"),
    "by a day": grouped("due"),
    "by how many they hold, a tie by their value": grouped(
        "state", order=by_measure("count", True)
    ),
    "every fold of a decimal": grouped(
        "customer",
        measures={
            "sum": folded("sum", "total"),
            "average": folded("avg", "total"),
            "least": folded("min", "total"),
            "greatest": folded("max", "total"),
            "how_many": folded("count", "total"),
            "different": folded("count_distinct", "total"),
        },
    ),
    "a median and a percentile of a decimal": grouped(
        "customer",
        measures={
            "median": folded("median", "total"),
            "ninth": folded("percentile", "total", argument=0.9),
        },
    ),
    "every fold of a whole number": grouped(
        "state",
        measures={
            "sum": folded("sum", "items"),
            "average": folded("avg", "items"),
            "least": folded("min", "items"),
            "greatest": folded("max", "items"),
        },
    ),
    "the first and the last of days and instants": grouped(
        "customer",
        measures={
            "first_due": folded("min", "due"),
            "last_due": folded("max", "due"),
            "first_issued": folded("min", "issued_at"),
            "last_issued": folded("max", "issued_at"),
        },
    ),
    "every one and any one": grouped(
        "customer",
        measures={
            "every": folded("bool_and", "settled"),
            "any": folded("bool_or", "settled"),
        },
    ),
    "by a sum: the one of nothing first ascending": grouped(
        "state", measures={"sum": folded("sum", "total")}, order=by_measure("sum")
    ),
    "by a sum: the one of nothing last descending": grouped(
        "state", measures={"sum": folded("sum", "total")}, order=by_measure("sum", True)
    ),
    "by the greatest decimal, as numbers": grouped(
        "customer",
        measures={"greatest": folded("max", "total")},
        order=by_measure("greatest"),
    ),
    "the groups whose sum is over a decimal": grouped(
        "customer",
        measures={"sum": folded("sum", "total")},
        where_measures=when("sum", ">", "9.70"),
    ),
    "the groups whose greatest is exactly a decimal": grouped(
        "customer",
        measures={"greatest": folded("max", "total")},
        where_measures=when("greatest", "=", "9.5"),
    ),
    "the groups that sum nothing": grouped(
        "state",
        measures={"sum": folded("sum", "total")},
        where_measures=when("sum", "is null", True),
    ),
    "the groups of two or more": grouped("customer", where_measures=when("count", ">=", 2)),
    "a page of the groups, and how many there are": grouped(
        "customer", pagination={"limit": 2, "strategy": {"rows": 1}}
    ),
    "every choice, the ones nobody has too": {
        "selection": when("items", ">", 9),
        **grouped({"field": "state", "fill": True}, measures={"sum": folded("sum", "total")}),
    },
    "yes and no, whoever has them": {
        "selection": when("items", ">", 50),
        **grouped({"field": "settled", "fill": True}),
    },
    "two levels, and the first rows of the deepest": {
        **ordered("-items", limit=1),
        **grouped("state", "settled", measures={"sum": folded("sum", "total")}),
    },
    "the months of each year, in UTC": grouped({"field": "issued_at", "grain": "month"}),
    "the months of each year, in La Paz": {
        "timezone": "America/La_Paz",
        **grouped(
            {"field": "issued_at", "grain": "month"}, measures={"sum": folded("sum", "total")}
        ),
    },
    "the months of days, the same everywhere": {
        "timezone": "Asia/Tokyo",
        **grouped({"field": "due", "grain": "month"}),
    },
    "the weeks, last first": grouped(
        {"field": "issued_at", "grain": "week"}, order=by_measure("issued_at", True)
    ),
    "the quarters": grouped({"field": "due", "grain": "quarter"}),
    "every day between two, the empty ones too": {
        "selection": when("due", "between", ["2026-01-08", "2026-01-12"]),
        **grouped({"field": "due", "grain": "day", "fill": True}),
    },
    "every month between two instants, in La Paz": {
        "timezone": "America/La_Paz",
        "selection": when(
            "issued_at", "between", ["2026-01-01T04:00:00Z", "2026-04-01T03:59:59Z"]
        ),
        **grouped({"field": "issued_at", "grain": "month", "fill": True}),
    },
    "every January whatever the year, in UTC": grouped(
        {"field": "issued_at", "part": "month"}
    ),
    "every January whatever the year, in La Paz": {
        "timezone": "America/La_Paz",
        **grouped({"field": "issued_at", "part": "month"}),
    },
    "by hour, in Tokyo": {
        "timezone": "Asia/Tokyo",
        **grouped({"field": "issued_at", "part": "hour"}),
    },
    "by day of the week, a day being the same everywhere": {
        "timezone": "Asia/Tokyo",
        **grouped({"field": "due", "part": "day_of_week"}),
    },
}
"""Groupings: what a group is, what it folds, and which come first."""

ASKED: list[dict[str, Any]] = [
    *({"name": name, **asked} for name, asked in PAGES.items()),
    *({"name": name, "selection": asked} for name, asked in FILTERS.items()),
    *({"name": f"dropped: {name}", "selection": asked} for name, asked in DROPPED.items()),
    *({"name": name, **asked} for name, asked in SPECIFICATIONS.items()),
    *({"name": name, **asked} for name, asked in CLOCKS.items()),
    *({"name": f"groups {name}", **asked} for name, asked in GROUPS.items()),
]


def criteria_of(asked: dict[str, Any]) -> Criteria:
    """The criteria of a question. It names what to bring, as every wire does: when a question
    says nothing, a reference to each record."""
    said = {name: asked[name] for name in asked if name in Criteria.model_fields}
    return Criteria.model_validate({"specification": {}, **said})


def in_context(asked: dict[str, Any]) -> AbstractContextManager[Any]:
    """The context the question is asked in: the clock of its caller, and what it filters by."""
    return use_context().scoped(
        {name: asked[name] for name in ("timezone", "since") if name in asked}
    )


def as_written(group: dict[str, Any]) -> dict[str, Any]:
    """A group as the file holds it: without the criteria that opens it, which each engine writes
    its own way and is held to by the records it brings."""
    told = {name: value for name, value in group.items() if name != "criteria"}
    return {**told, "groups": [as_written(one) for one in group["groups"]]}


def answers_of(repository: Any, asked: dict[str, Any]) -> list[dict[str, Any]]:
    """Every page of what is asked, as a wire writes it, each asked with the cursor before it."""
    criteria, answers = criteria_of(asked), []
    with in_context(asked):
        while True:
            page = repository.search(Invoice, criteria)
            answer = ResponseInvoices.of(page, criteria)
            if criteria.grouping.asked:
                answer.groups = repository.group_by_levels(Invoice, criteria)
                answer.groups_count = repository.count_groups(Invoice, criteria)
            told = answer.model_dump(mode="json")
            told.pop("model_version")  # the contract says it
            if "groups" in told:
                told["groups"] = [as_written(one) for one in told["groups"]]
            answers.append(told)
            if page.cursor is None:
                return answers
            criteria = criteria.resuming_from(page.cursor)


def number_of(measured: Any) -> Any:
    """What a group measured, a number by its amount to six places: an average has as many as its
    engine gives it, and SQLite adds a sum of decimals as floats. Anything else as it is."""
    if measured is None or isinstance(measured, bool):
        return measured
    try:
        return round(Decimal(str(measured)), 6)
    except InvalidOperation:
        return measured


def comparable(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The groups of an answer as two engines compare them (`number_of`)."""
    return [
        {
            **group,
            "measures": {name: number_of(one) for name, one in group["measures"].items()},
            "groups": comparable(group["groups"]),
        }
        for group in groups
    ]


def test_the_file_holds_what_memory_answers():
    """Compared as it is written, to the last place: this engine wrote it."""
    written = json.loads(ANSWERS.read_text()) if ANSWERS.exists() else None

    assert written == json.loads(
        json.dumps(document())
    ), "run `make criteria-contract` to write it"


@pytest.mark.parametrize("asked", ASKED, ids=lambda asked: asked["name"])
def test_a_group_opens_on_the_records_it_counts(asked: dict[str, Any]):
    criteria, store = criteria_of(asked), held_in_memory()
    if not criteria.grouping.asked:
        pytest.skip("asks for no groups")

    with in_context(asked):
        walk = list(store.group_by_levels(Invoice, criteria))
        while walk:
            group = walk.pop()
            if group.openable:
                assert store.count(Invoice, group.criteria).value == group.count, group.value
            walk.extend(group.groups)


def held_in_memory() -> MemoryRepository:
    return MemoryRepository(*invoices())


def document() -> dict[str, Any]:
    """What the three engines read."""
    store = held_in_memory()
    return {
        "about": ABOUT,
        "contract": contract_of(Invoice),
        "records": [
            json_serializer(Invoice).dump_python(one, mode="json") for one in invoices()
        ],
        "questions": [{**asked, "answers": answers_of(store, asked)} for asked in ASKED],
    }


def write_answers() -> Path:
    """Writes the file, a record and a question to a line: an answer that changes is one line
    that changes. Called by `make criteria-contract`."""
    parts = []
    for name, value in document().items():
        if isinstance(value, list):
            lines = ",\n    ".join(json.dumps(one, ensure_ascii=False) for one in value)
            parts.append(f'  "{name}": [\n    {lines}\n  ]')
        else:
            parts.append(f'  "{name}": {json.dumps(value, ensure_ascii=False)}')
    ANSWERS.write_text("{\n" + ",\n".join(parts) + "\n}\n")
    return ANSWERS


if __name__ == "__main__":
    print(f"wrote {write_answers()}")
