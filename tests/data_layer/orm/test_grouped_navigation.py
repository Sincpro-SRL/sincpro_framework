"""Navigating a grouped list the way a screen does it, on every store the same (#391).

A register of members grouped by surname has far more groups than a screen shows. The screen asks
for a page of groups and how many there are, offers «more groups», opens one group to see the
level below it — paged the same way — and pages the rows inside the group it reached. Odoo's
grouped lists work like that; this is the contract that lets one do it, and it must answer the
same on the memory double and on the database, or a screen tested on one breaks on the other.
"""

from dataclasses import dataclass

import pytest
from sqlalchemy import Column, Integer, Text
from sqlalchemy.orm import registry

from sincpro_framework import UseFramework
from sincpro_framework.data_layer.orm import Repository, map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import entity_table
from sincpro_framework.data_layer.repositories.memory_repository import MemoryRepository
from sincpro_framework.ddd import (
    Bucket,
    Criteria,
    Entity,
    EntityReads,
    ResponsePaginatedQuery,
    Search,
)

from .engines import ENGINES, fresh


@dataclass
class Member(Entity):
    surname: str = ""
    city: str = ""
    fee: int = 0


class ResponseMembers(ResponsePaginatedQuery):
    members: list[Member]


class QueryListMembers(Search[Member, ResponseMembers]):
    pass


members = registry()
map_aggregates(
    members,
    {
        Member: entity_table(
            "gn_member",
            members.metadata,
            Column("surname", Text, nullable=False),
            Column("city", Text, nullable=False),
            Column("fee", Integer, nullable=False),
        )
    },
)

SURNAMES = ["Arce", "Blanco", "Choque", "Duran", "Flores", "Gomez", "Huanca"]
CITIES = ["La Paz", "Oruro", "Sucre"]


def register() -> list[Member]:
    """Seven surnames over three cities, three members each: 63 members, every surname and every
    city the same size, so any order by count ties and only the tiebreak decides."""
    return [
        Member(surname=surname, city=city, fee=fee)
        for surname in SURNAMES
        for city in CITIES
        for fee in (10, 20, 30)
    ]


@pytest.fixture(params=["memory", *ENGINES], ids=lambda one: one.split(":")[0].split("+")[0])
def bus(request) -> UseFramework:
    if request.param == "memory":
        repository = MemoryRepository()
    else:
        repository = Repository(fresh(request.param, members.metadata))
    repository.save(register())
    framework = UseFramework("grouped-navigation", log_after_execution=False)
    framework.add_dependency("repository", repository)

    @framework.feature(QueryListMembers)
    class MemberReads(EntityReads[Member]):
        pass

    return framework


def listed(bus: UseFramework, criteria: dict) -> ResponseMembers:
    return bus(QueryListMembers(criteria=Criteria.model_validate(criteria)), ResponseMembers)


def groups_of(answer: ResponseMembers) -> list[Bucket]:
    assert answer.groups is not None, "a criteria that groups is answered with its groups"
    return answer.groups


def by_surname(limit: int, offset: int = 0, order: list | None = None) -> dict:
    return {
        "grouping": {
            "group_by": [{"field": "surname"}],
            "order": order or [],
            "pagination": {"limit": limit, "strategy": {"rows": offset}},
        },
        "pagination": {"limit": 0},
        "count": "exact",
    }


def test_the_first_screen_is_a_page_of_groups_how_many_there_are_and_no_records(bus):
    """`limit: 0` is «the groups, not the rows»: nothing is read for records nobody will see,
    and the count still says how many members the list holds."""
    answer = listed(bus, by_surname(limit=3))

    assert [one.value for one in groups_of(answer)] == ["Arce", "Blanco", "Choque"]
    assert answer.groups_count == 7
    assert answer.members == []
    assert answer.count is not None and answer.count.value == 63


def test_more_groups_walks_every_group_once_even_when_they_all_tie(bus):
    """Ordered by count, every surname ties: the groups' own value breaks the tie, so the page
    after is the page after and no group repeats or goes missing."""
    by_count = [{"field": "count", "descending": True}]

    pages = [listed(bus, by_surname(3, offset, by_count)) for offset in (0, 3, 6)]

    walked = [one.value for page in pages for one in groups_of(page)]
    assert walked == SURNAMES
    assert [page.groups_count for page in pages] == [7, 7, 7]


def test_a_short_last_page_and_a_page_past_the_end_still_know_the_total(bus):
    assert listed(bus, by_surname(limit=5, offset=5)).groups_count == 7
    past = listed(bus, by_surname(limit=5, offset=20))
    assert (groups_of(past), past.groups_count) == ([], 7)


def test_every_group_at_once_counts_them_without_a_page(bus):
    answer = listed(bus, {"grouping": {"group_by": [{"field": "surname"}]}})

    assert len(groups_of(answer)) == answer.groups_count == 7


def test_groups_left_out_by_what_they_measured_are_not_counted(bus):
    crowded = {
        "grouping": {
            "group_by": [{"field": "surname"}],
            "where_measures": {"field": "count", "operator": ">", "value": 100},
            "pagination": {"limit": 3},
        }
    }

    answer = listed(bus, crowded)

    assert (groups_of(answer), answer.groups_count) == ([], 0)


def test_opening_a_group_asks_for_the_level_below_it_paged_the_same_way(bus):
    """The drill-down Odoo calls lazy: the bucket's criteria with the next level as a grouping
    of its own. That level is then the first one, so its page and its total work the same."""
    arce = groups_of(listed(bus, by_surname(limit=3)))[0]
    below = arce.criteria.model_dump(mode="json") | {
        "grouping": {"group_by": [{"field": "city"}], "pagination": {"limit": 2}},
        "pagination": {"limit": 0},
    }

    answer = listed(bus, below)

    assert [(one.value, one.count) for one in groups_of(answer)] == [
        ("La Paz", 3),
        ("Oruro", 3),
    ]
    assert answer.groups_count == 3


def test_the_rows_of_a_group_are_paged_inside_it(bus):
    city = listed(bus, {"grouping": {"group_by": [{"field": "surname"}, {"field": "city"}]}})
    sucre = groups_of(city)[0].groups[2]
    first = sucre.criteria.model_dump(mode="json") | {
        "order": [{"field": "fee"}],
        "pagination": {"limit": 2},
    }

    page = listed(bus, first)
    rest = listed(
        bus, Criteria.model_validate(first).resuming_from(page.cursor).model_dump(mode="json")
    )

    assert [(one.surname, one.city, one.fee) for one in page.members] == [
        ("Arce", "Sucre", 10),
        ("Arce", "Sucre", 20),
    ]
    assert [one.fee for one in rest.members] == [30] and rest.cursor is None


def test_a_page_of_groups_pages_the_first_level_and_brings_the_levels_below_whole(bus):
    """One rule on every store: `grouping.pagination` pages the first level. A screen that
    wants the level below paged opens the group instead."""
    both = {
        "grouping": {
            "group_by": [{"field": "surname"}, {"field": "city"}],
            "pagination": {"limit": 2},
        }
    }

    answer = listed(bus, both)

    assert [one.value for one in groups_of(answer)] == ["Arce", "Blanco"]
    assert all([inner.value for inner in one.groups] == CITIES for one in groups_of(answer))


def test_the_rows_of_a_page_of_groups_are_read_on_the_deepest_level_only(bus):
    """A group above another shows the groups below it, not rows: its ids would be read for a
    list nobody draws."""
    both = {
        "grouping": {
            "group_by": [{"field": "surname"}, {"field": "city"}],
            "pagination": {"limit": 2},
        },
        "order": [{"field": "fee"}],
        "pagination": {"limit": 1},
    }

    answer = listed(bus, both)

    for surname in groups_of(answer):
        assert (surname.ids, surname.cursor) == ([], None)
        assert all(len(city.ids) == 1 and city.cursor for city in surname.groups)


def test_the_records_beside_a_page_of_groups_belong_to_that_page(bus):
    """With rows asked, every group of the page brings its first ones — and only the groups of
    the page: a page of two surnames does not read the other five."""
    two = {
        "grouping": {"group_by": [{"field": "surname"}], "pagination": {"limit": 2}},
        "order": [{"field": "fee"}],
        "pagination": {"limit": 1},
    }

    answer = listed(bus, two)

    assert {one.surname for one in answer.members} <= {"Arce", "Blanco"}


def test_groups_are_ordered_by_a_field_of_the_level_below(bus):
    """An order names a level, a measure or `count`; a level orders its own groups and leaves
    the levels above it as they were."""
    cities_backwards = {
        "grouping": {
            "group_by": [{"field": "surname"}, {"field": "city"}],
            "order": [{"field": "city", "descending": True}],
        }
    }

    answer = listed(bus, cities_backwards)

    assert [one.value for one in groups_of(answer)] == SURNAMES
    assert [one.value for one in groups_of(answer)[0].groups] == list(reversed(CITIES))
