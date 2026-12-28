"""A value changed inside — a key of a dict, an item of a list, a field of a model — told from the
value it was.

    tags = invoice.tags                    ["new"]
    before = copy.deepcopy(tags)           taken because `can_change_inside(tags)`
    tags.append("urgent")
    differs(tags, before)     ->  True

Context: an assignment shows by itself, the attribute holds another object. A change inside does
not, the object is still the same: only a copy of what it was tells it.
"""

from datetime import date, time, timedelta
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID

UNCHANGEABLE = (
    str,
    bytes,
    int,
    float,
    bool,
    Decimal,
    date,
    time,
    timedelta,
    UUID,
    Enum,
)
"""Values nothing can change inside. A `datetime` is a `date`."""


def can_change_inside(value: Any) -> bool:
    """Whether `value` may be the same object later and not the same value: a dict, a list, a set,
    an array, a model, a dataclass — any object that compares by value —, and a tuple or a
    frozenset that holds one.

        can_change_inside("text")                 ->  False
        can_change_inside(["new"])                ->  True
        can_change_inside((1, 2))                 ->  False
        can_change_inside((Stop(city="Sucre"),))  ->  True      the city of the stop

    An object without an `__eq__` of its own is `False`: it is unlike any copy of it, so it would
    count as changed every time. What replaces it is assigned.
    """
    if value is None or isinstance(value, UNCHANGEABLE):
        return False
    if isinstance(value, tuple | frozenset):
        return any(can_change_inside(one) for one in value)
    return type(value).__eq__ is not object.__eq__


def differs(value: Any, before: Any) -> bool:
    """Whether `value` is no longer what `before`, the copy taken of it, says it was.

        differs(["new", "urgent"], ["new"])                  ->  True
        differs(numpy.array([1, 2]), numpy.array([1, 2]))    ->  False

    An array answers item by item: one that differs is enough. A value that cannot be compared with
    its copy — two arrays of other lengths — is taken as changed: written once too often, never
    lost.
    """
    try:
        unlike = value != before
        return bool(unlike.any()) if hasattr(unlike, "any") else bool(unlike)
    except (
        Exception
    ):  # noqa: BLE001 - whatever an `__eq__` raises, it did not say they are equal
        return True
