"""How a type reads without the modules its names live in — to a person, and to a contract that a
move between modules must not change, nor the Python it runs on."""

import re
from types import NoneType, UnionType
from typing import Annotated, Any, Literal, Union, get_args, get_origin

QUOTED_QUALIFIED_OR_ADDRESS = re.compile(
    r"""(?P<quoted>'[^']*'|"[^"]*")|\b(?:[A-Za-z_]\w*\.)+(?P<name>[A-Za-z_]\w*)"""
    r"""|\ at\ 0x[0-9a-fA-F]+"""
)
"""A quoted text, left as it is — a `Literal`'s value, a forward reference —, a dotted name, or
where an object of this process is in memory."""


def _without_modules(text: str) -> str:
    """`text` with each dotted name by its last part, and no address: the same text in every
    process.

        "billing.domain.Line"                          ->  "Line"
        "AfterValidator(func=<function upper at 0x1>)"  ->  "AfterValidator(func=<function upper>)"
    """
    return QUOTED_QUALIFIED_OR_ADDRESS.sub(
        lambda found: found["quoted"] or found["name"] or "", text
    )


def type_name(annotation: Any) -> str:
    """A type as an annotation writes it, each class by its name alone.

        type_name(Decimal)                          ->  "Decimal"
        type_name(list[billing.domain.sale.Line])   ->  "list[Line]"
        type_name(Review | None)                    ->  "Review | None"
        type_name(Optional[Review])                 ->  "Review | None"
        type_name(EntityID[Project])                ->  "EntityID[Project]"
        type_name(Literal["a.b"])                   ->  "Literal['a.b']"

    Context: a union is written by its members. Python 3.14 says `Review | None` of the
    `Optional[Review]` that 3.12 says as it is, and one model has one version on both.
    """
    if annotation is None or annotation is NoneType:
        return "None"
    if annotation is Ellipsis:
        return "..."
    if isinstance(annotation, list):  # what a `Callable` takes
        return f"[{', '.join(type_name(one) for one in annotation)}]"
    origin, arguments = get_origin(annotation), get_args(annotation)
    if origin in (Union, UnionType):
        return " | ".join(type_name(one) for one in arguments)
    if isinstance(annotation, type) and not getattr(annotation, "__args__", None):
        return annotation.__name__
    written = _without_modules(str(annotation))
    if not arguments or origin is Literal:
        return written
    if origin is Annotated:
        said = [
            type_name(arguments[0]),
            *(_without_modules(repr(one)) for one in arguments[1:]),
        ]
    else:
        said = [type_name(one) for one in arguments]
    return f"{written.partition('[')[0]}[{', '.join(said)}]"
