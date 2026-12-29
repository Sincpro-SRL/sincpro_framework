"""The name of a class where many are defined side by side: under `$defs` in a schema, under
`components/schemas` in a document."""

import re
from collections.abc import Container
from functools import lru_cache
from itertools import count
from typing import Any


@lru_cache(maxsize=None)
def definition_names(declared: Any) -> tuple[str, str]:
    """How pydantic names a class in a schema: by its own name, and with its module before it, for
    when another class of that schema shares it.

    definition_names(sales.Line)     ->  ("Line", "sales__domain__Line")
    definition_names(Page[Invoice])  ->  ("Page_Invoice_", "billing__dtos__Page_Invoice_")
    """
    name = declared.__name__
    whole = f"{declared.__module__}.{getattr(declared, '__qualname__', name)}"
    own, qualified = (
        re.sub(r"[^a-zA-Z0-9.\-_]", "_", one).replace(".", "__") for one in (name, whole)
    )
    return own, qualified


def free_name(name: str, taken: Container[str]) -> str:
    """`name`, or the first of `name-2`, `name-3`, … that `taken` does not hold.

    free_name("courses.Session", {"Session"})                     ->  "courses.Session"
    free_name("courses.Session", {"Session", "courses.Session"})  ->  "courses.Session-2"
    """
    if name not in taken:
        return name
    return next(one for number in count(2) if (one := f"{name}-{number}") not in taken)
