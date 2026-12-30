"""The names of a generated client: each a valid Python name, claimed once in its file."""

import keyword
import re

from sincpro_framework.common.naming import pascal, snake

ROLE_PREFIXES = ("Command", "Query")
"""What a DTO's name says of its role, which a method of a client does not repeat."""


def class_name(name: str) -> str:
    """`name` as a class is named, any character Python refuses taken as a space.

    class_name("Page[Invoice]")   ->  "PageInvoice"
    class_name("Any_")            ->  "Any"
    """
    found = pascal(re.sub(r"\W+", "_", name))
    return f"Type{found}" if not found or found[0].isdigit() else found


def member_name(value: str) -> str:
    """An enum's value as its member is named: `"in progress"` -> `IN_PROGRESS`."""
    found = re.sub(r"\W+", "_", snake(value)).strip("_").upper()
    return f"VALUE_{found}".rstrip("_") if not found or found[0].isdigit() else found


def method_name(operation: str) -> str:
    """An operation's method: `"CommandOpenAccount"` -> `open_account`."""
    for prefix in ROLE_PREFIXES:
        if operation.startswith(prefix) and operation != prefix:
            operation = operation.removeprefix(prefix)
            break
    found = snake(class_name(operation))
    return f"{found}_" if keyword.iskeyword(found) else found


class Claimed:
    """The names taken in one scope: the first to ask has the name, the next one a number."""

    def __init__(self, *reserved: str) -> None:
        self._taken = set(reserved)

    def claim(self, name: str) -> str:
        """`name`, or `name2`, `name3`… when it is taken."""
        found, number = name, 1
        while found in self._taken:
            number += 1
            found = f"{name}{number}"
        self._taken.add(found)
        return found
