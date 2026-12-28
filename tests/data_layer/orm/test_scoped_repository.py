"""A repository narrowed to what a caller may see: every reading filtered, every write checked,
and an aggregate that cannot express the scope refused outright.

The last one is the test worth reading twice. A scope that is silently dropped reads the whole
table, which is the one failure this exists to prevent, so it fails loudly instead.
"""

from dataclasses import dataclass

import pytest
from sqlalchemy import Column, ForeignKey, Text
from sqlalchemy.orm import registry

from sincpro_framework import exceptions
from sincpro_framework.data_layer.orm import map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.repository import Repository
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import (
    entity_table,
)
from sincpro_framework.ddd import Entity, Specification, Through
from sincpro_framework.ddd.criteria import (
    Condition,
    Criteria,
    Grouping,
    GroupingLevel,
    Operator,
)

from .engines import ENGINES, fresh
from .models import ROW_COUNT, Note, Notes, Thing, Things, a_thing

MINE = Criteria(selection=Condition(field="owner", value="owner-1"))
BIG = Criteria(selection=Condition(field="size", value=2, operator=Operator.GTE))


@dataclass
class Country(Entity):
    name: str = ""


@dataclass
class Buyer(Entity):
    owner: str = ""
    name: str = ""


@dataclass
class Purchase(Entity):
    owner: str = ""
    buyer_id: str | None = None
    country_id: str | None = None
    buyer: Buyer | None = None
    country: Country | None = None


purchases = registry()
map_aggregates(
    purchases,
    {
        Country: entity_table("scoped_country", purchases.metadata, Column("name", Text)),
        Buyer: entity_table(
            "scoped_buyer", purchases.metadata, Column("owner", Text), Column("name", Text)
        ),
        Purchase: entity_table(
            "scoped_purchase",
            purchases.metadata,
            Column("owner", Text),
            Column("buyer_id", Text, ForeignKey("scoped_buyer.id")),
            Column("country_id", Text, ForeignKey("scoped_country.id")),
        ),
    },
)


@pytest.fixture
def scoped(store: Repository) -> Repository:
    return store.narrowed(MINE)


def test_every_reading_is_filtered(scoped: Repository, store: Repository, things):
    mine = [one for one in things if one.owner == "owner-1"]

    assert scoped.count(Things).value == len(mine)
    assert {one.thing_id for one in scoped.fetch_all(Things)} == {
        one.thing_id for one in mine
    }
    assert (
        scoped.exists(Things, Criteria(selection=Condition(field="owner", value="owner-2")))
        is False
    )
    assert store.count(Things).value == ROW_COUNT  # the wide one is untouched


def test_a_record_outside_the_scope_is_not_found_by_id_or_by_browse(
    scoped: Repository, things
):
    theirs = next(one for one in things if one.owner == "owner-2")

    assert scoped.get(Things, theirs.thing_id) is None
    assert scoped.browse(Things, [theirs.thing_id]).ids == []


def test_the_scope_reaches_grouping_and_totals(scoped: Repository, things):
    mine = [one for one in things if one.owner == "owner-1"]

    assert scoped.measures(Things, None, weight=("sum", "size")) == {
        "weight": sum(one.size for one in mine)
    }
    assert {row["owner"] for row in scoped.group_by(Things, ["owner"])} == {"owner-1"}


def test_writing_outside_the_scope_is_refused(scoped: Repository):
    theirs = a_thing(2)  # owner-2

    with pytest.raises(exceptions.ProgrammingError, match="outside what this repository"):
        scoped.save(theirs)
    with pytest.raises(exceptions.ProgrammingError):
        scoped.remove(theirs)
    with pytest.raises(exceptions.ProgrammingError):
        scoped.save([a_thing(1), theirs])


def test_writing_inside_the_scope_goes_through(scoped: Repository):
    mine = Thing(
        thing_id="th_9001",
        name="mine",
        size=1,
        tags=[],
        made_at=a_thing(1).made_at,
        owner="owner-1",
    )

    scoped.save(mine)

    assert scoped.get(Things, "th_9001") is not None


def test_narrowing_again_narrows_further(scoped: Repository, things):
    tighter = scoped.narrowed(BIG)

    kept = [one for one in things if one.owner == "owner-1" and one.size >= 2]
    assert tighter.count(Things).value == len(kept)
    assert tighter.count(Things).value < scoped.count(Things).value


def test_an_aggregate_that_cannot_answer_the_scope_is_refused_and_not_read_wide(
    store: Repository,
):
    """`Note` has no `owner`: dropping the condition would hand over every note."""
    scoped = store.narrowed(MINE)
    store.save(Note(title="not mine"))

    with pytest.raises(exceptions.ProgrammingError, match="cannot answer the scope"):
        scoped.search(Notes)
    with pytest.raises(exceptions.ProgrammingError):
        scoped.count(Notes)


def test_a_unit_of_work_of_a_scoped_repository_stays_scoped(scoped: Repository, things):
    with scoped.context() as unit:
        assert unit.count(Things).value == len(
            [one for one in things if one.owner == "owner-1"]
        )
        with pytest.raises(exceptions.ProgrammingError):
            unit.save(a_thing(2))


@pytest.fixture(params=ENGINES)
def purchased(request) -> Repository:
    """Two purchases of `owner-1`: one by its own buyer, the other by one of `owner-2`."""
    store = Repository(fresh(request.param, purchases.metadata))
    store.save(
        [
            Country(id="bolivia", name="Bolivia"),
            Buyer(id="ana", owner="owner-1", name="Ana"),
            Buyer(id="beto", owner="owner-2", name="Beto"),
            Purchase(id="1", owner="owner-1", buyer_id="ana", country_id="bolivia"),
            Purchase(id="2", owner="owner-1", buyer_id="beto", country_id="bolivia"),
        ]
    )
    return store.narrowed(MINE)


def test_a_filter_and_a_group_that_cross_tell_nothing_from_outside_the_scope(purchased):
    """Read with its buyer, the second purchase has none: the buyer is outside. Asking for it by
    name finds nothing, and no group is called like it."""
    with_buyer = Criteria(specification=Specification({"buyer": Criteria()}))
    of = {
        name: Criteria(
            selection=Through(through="buyer", selection=Condition(field="name", value=name))
        )
        for name in ("Ana", "Beto")
    }
    by_name = Criteria(grouping=Grouping(group_by=(GroupingLevel(field="buyer.name"),)))

    read = {
        one.id: one.buyer and one.buyer.name for one in purchased.search(Purchase, with_buyer)
    }
    groups = purchased.group_by_levels(Purchase, by_name)

    assert read == {"1": "Ana", "2": None}
    assert [purchased.count(Purchase, of[name]).value for name in ("Ana", "Beto")] == [1, 0]
    assert [(one.value, one.count) for one in groups] == [("Ana", 1), (None, 1)]
    assert [purchased.search(Purchase, one.criteria).ids for one in groups] == [["1"], ["2"]]


def test_a_filter_crosses_to_a_class_that_has_nothing_of_the_scope(purchased):
    """A country is nobody's: it has no owner, so nothing of another owner is told by its name."""
    in_bolivia = Criteria(
        selection=Through(
            through="country", selection=Condition(field="name", value="Bolivia")
        )
    )

    assert purchased.count(Purchase, in_bolivia).value == 2
