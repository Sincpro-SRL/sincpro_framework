"""What tells that a value changed inside, the same for every store: a copy of what it was, taken only
of a value that can change, and one answer to whether it is still like it.
"""

from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from enum import StrEnum
from uuid import uuid4

import pytest
from pydantic import BaseModel

from sincpro_framework.common.changes import can_change_inside, differs


class Color(StrEnum):
    RED = "red"


class Stop(BaseModel):
    city: str = ""


@dataclass
class Box:
    width: int = 1
    labels: list[str] = field(default_factory=list)


class Handle:
    """It does not say whether it equals another."""


@pytest.mark.parametrize(
    "value",
    [
        None,
        "text",
        b"bytes",
        1,
        1.5,
        True,
        Decimal("1.50"),
        date(2026, 1, 1),
        datetime(2026, 1, 1, tzinfo=UTC),
        time(8, 30),
        timedelta(days=1),
        uuid4(),
        Color.RED,
        (1, "two", (3,)),
        frozenset({1, 2}),
        Handle(),
        Box,
    ],
    ids=lambda one: type(one).__name__,
)
def test_a_value_nothing_can_change_inside_needs_no_copy(value):
    assert not can_change_inside(value)


@pytest.mark.parametrize(
    ("value", "change"),
    [
        ({"city": "La Paz"}, lambda one: one.update(city="Sucre")),
        ([1], lambda one: one.append(2)),
        ({1}, lambda one: one.add(2)),
        (bytearray(b"a"), lambda one: one.append(98)),
        (OrderedDict(a=1), lambda one: one.update(a=2)),
        (Stop(city="La Paz"), lambda one: setattr(one, "city", "Sucre")),
        (Box(), lambda one: one.labels.append("fragile")),
        ((Stop(city="La Paz"),), lambda one: setattr(one[0], "city", "Sucre")),
        ((1, (["a"],)), lambda one: one[1][0].append("b")),
    ],
    ids=lambda one: "" if callable(one) else type(one).__name__,
)
def test_a_value_changed_inside_is_unlike_the_copy_taken_before(value, change):
    assert can_change_inside(value)
    before = deepcopy(value)
    assert not differs(value, before)

    change(value)

    assert differs(value, before)


def test_an_array_is_compared_item_by_item():
    numpy = pytest.importorskip("numpy")
    embedding = numpy.array([0.1, 0.2, 0.3])
    assert can_change_inside(embedding)
    before = deepcopy(embedding)
    assert not differs(embedding, before)

    embedding[0] = 9.0

    assert differs(embedding, before)
    assert differs(embedding, numpy.array([9.0, 0.2]))
    assert differs(embedding, None)


def test_a_value_that_cannot_be_compared_is_taken_as_changed():
    """Written once too often, never lost."""

    class Broken:
        def __eq__(self, other: object) -> bool:
            raise LookupError("no answer")

    assert differs(Broken(), Broken())
