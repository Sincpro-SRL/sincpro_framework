"""How a type reads without the modules its names live in — to a person, and to a contract that a
move between modules must not change."""

import re
from typing import Any

QUOTED_OR_QUALIFIED = re.compile(
    r"""(?P<quoted>'[^']*'|"[^"]*")|\b(?:[A-Za-z_]\w*\.)+(?P<name>[A-Za-z_]\w*)"""
)
"""A quoted text, left as it is — a `Literal`'s value, a forward reference —, or a dotted name."""


def type_name(annotation: Any) -> str:
    """A type as an annotation writes it, each class by its name alone.

    type_name(Decimal)                          ->  "Decimal"
    type_name(list[billing.domain.sale.Line])   ->  "list[Line]"
    type_name(Review | None)                    ->  "Review | None"
    type_name(EntityID[Project])                ->  "EntityID[Project]"
    type_name(Literal["a.b"])                   ->  "Literal['a.b']"
    """
    if isinstance(annotation, type) and not getattr(annotation, "__args__", None):
        return annotation.__name__
    return QUOTED_OR_QUALIFIED.sub(
        lambda found: found["quoted"] or found["name"],
        str(annotation).replace("NoneType", "None"),
    )
