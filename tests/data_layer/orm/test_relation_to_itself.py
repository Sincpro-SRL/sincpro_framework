"""A class related to itself — the category a category is in, the ones inside it, the ones like it
— filtered through each relation, answered the same by memory and by SQL.

    food ── fruit ── apple      apple is like pear
                  └─ pear       saw is like apple
    tools ─ saw
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Self

import pytest
from sqlalchemy import Column, ForeignKey, Integer, Table, Text
from sqlalchemy.orm import registry

from sincpro_framework.data_layer.orm import TableRelation, map_aggregates
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.repository import Repository
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table import (
    entity_table,
)
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Condition, Criteria, Entity, Not, Through
from sincpro_framework.ddd.criteria import Expression, Grouping, GroupingLevel
from sincpro_framework.ddd.repositories.data_filters import DataFilter, DataFilters

from .engines import ENGINES, fresh


@dataclass
class Category(Entity):
    name: str = ""
    size: int = 0
    parent_id: str | None = None
    parent: Self | None = None
    children: list[Self] = field(default_factory=list)
    similar: "list[Category]" = field(default_factory=list)


tables = registry()
likeness = Table(
    "category_likeness",
    tables.metadata,
    Column("category_id", Text, ForeignKey("category.id"), primary_key=True),
    Column("other_id", Text, ForeignKey("category.id"), primary_key=True),
)
map_aggregates(
    tables,
    {
        Category: entity_table(
            "category",
            tables.metadata,
            Column("name", Text, nullable=False),
            Column("size", Integer, nullable=False),
            Column("parent_id", Text, ForeignKey("category.id")),
        )
    },
    relations={
        Category: {
            "parent": TableRelation.foreign_key(Category, "parent_id"),
            "children": TableRelation.foreign_key(Category, "parent_id", owned=False),
            "similar": TableRelation.many_to_many(
                Category, likeness, "category_id", "other_id"
            ),
        }
    },
)


def catalog() -> list[Category]:
    """Every category, each with its parent before it."""
    named = {
        name: Category(id=name, name=name, size=size, parent_id=parent)
        for size, (name, parent) in enumerate(
            [
                ("food", None),
                ("fruit", "food"),
                ("apple", "fruit"),
                ("pear", "fruit"),
                ("tools", None),
                ("saw", "tools"),
            ]
        )
    }
    named["apple"].similar = [named["pear"]]
    named["saw"].similar = [named["apple"]]
    return list(named.values())


def in_memory() -> MemoryRepository:
    categories = catalog()
    named = {one.id: one for one in categories}
    for one in categories:
        if one.parent_id is not None:
            one.parent = named[one.parent_id]
            named[one.parent_id].children.append(one)
    return MemoryRepository().add(*categories)


def in_sql(url: str) -> Repository:
    store = Repository(fresh(url, tables.metadata))
    store.save(catalog())
    return store


@pytest.fixture(params=["memory", *ENGINES])
def store(request) -> MemoryRepository | Repository:
    return in_memory() if request.param == "memory" else in_sql(request.param)


def named(through: str, name: str) -> Through:
    return Through(through=through, selection=Condition(field="name", value=name))


def answering(store: MemoryRepository | Repository, selection: Expression) -> list[str]:
    return sorted(one.id for one in store.search(Category, Criteria(selection=selection)))


@pytest.mark.parametrize(
    "selection, expected",
    [
        (named("parent", "fruit"), ["apple", "pear"]),
        (named("parent", "apple"), []),
        (named("children", "fruit"), ["food"]),
        (
            Not(negate=named("children", "fruit")),
            ["apple", "fruit", "pear", "saw", "tools"],
        ),
        (named("similar", "pear"), ["apple"]),
        (Through(through="parent", selection=named("parent", "food")), ["apple", "pear"]),
        (Through(through="children", selection=named("children", "pear")), ["food"]),
        (Through(through="parent", selection=named("children", "pear")), ["apple", "pear"]),
        (Through(through="similar", selection=named("parent", "fruit")), ["apple", "saw"]),
    ],
    ids=[
        "by-its-parent",
        "by-a-parent-of-nothing",
        "by-a-child",
        "by-no-child",
        "by-one-like-it",
        "by-its-parent-s-parent",
        "by-a-child-of-a-child",
        "by-a-sibling-or-itself",
        "by-the-parent-of-one-like-it",
    ],
)
def test_a_filter_crosses_a_relation_of_a_class_with_itself(store, selection, expected):
    assert answering(store, selection) == expected


def test_a_write_by_criteria_crosses_it_too(store):
    in_fruit = Criteria(selection=named("parent", "fruit"))

    assert store.update_all(Category, in_fruit, {"size": 100}) == 2

    assert answering(store, Condition(field="size", value=100)) == ["apple", "pear"]


def test_a_rule_that_crosses_it_is_read_as_the_project_wrote_it(store):
    """The rule: only what is inside `fruit`. `fruit` itself is out of it, so nobody reads it nor
    learns its name by asking for what is inside; and the rule, which names it, still answers.
    """

    class InsideFruit(DataFilter):
        name = "inside_fruit"

        def criteria(self, aggregate: type) -> Criteria | None:
            return Criteria(selection=named("parent", "fruit"))

    with DataFilters.applied(InsideFruit()):
        assert answering(store, Condition(field="name", value="fruit")) == []
        assert answering(store, named("parent", "fruit")) == []
        assert answering(store, named("similar", "pear")) == ["apple"]
        assert store.count(Category).value == 2


@pytest.fixture(params=ENGINES)
def sql_store(request) -> Repository:
    return in_sql(request.param)


@pytest.mark.parametrize("path", ["parent.name", "parent.parent.name"])
def test_opening_a_group_by_the_name_of_its_parent_selects_what_it_counted(
    sql_store, path: str
):
    by_name = Criteria(grouping=Grouping(group_by=(GroupingLevel(field=path),)))

    groups = sql_store.group_by_levels(Category, by_name)

    opened: Callable[[Criteria], int] = lambda one: len(sql_store.fetch_all(Category, one))
    assert {one.value: one.count for one in groups} == (
        {"food": 1, "fruit": 2, "tools": 1, None: 2}
        if path == "parent.name"
        else {"food": 2, None: 4}
    )
    assert all(opened(one.criteria) == one.count for one in groups)
