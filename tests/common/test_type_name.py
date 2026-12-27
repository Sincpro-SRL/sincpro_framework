"""How a type reads to a person or a contract: its names, never the modules they live in."""

import typing
from collections.abc import Callable
from decimal import Decimal

import pytest

from sincpro_framework.common.naming import type_name


class Review:
    class Note:
        pass


@pytest.mark.parametrize(
    ("annotation", "read"),
    [
        (str, "str"),
        (Decimal, "Decimal"),
        (Review, "Review"),
        (Review | None, "Review | None"),
        (list[Review], "list[Review]"),
        (dict[str, tuple[Review, ...]], "dict[str, tuple[Review, ...]]"),
        (typing.Optional[Review], "Review | None"),
        (typing.Optional[typing.Literal["a.b"]], "Literal['a.b'] | None"),
        (list[typing.Optional[Review]], "list[Review | None]"),
        (Callable[[Review], typing.Optional[int]], "Callable[[Review], int | None]"),
        (Callable[..., Review], "Callable[..., Review]"),
        (typing.Annotated[typing.Optional[Review], "a.b"], "Annotated[Review | None, 'a.b']"),
        (type(None) | int, "None | int"),
        (typing.Literal["a.b", "c"], "Literal['a.b', 'c']"),
    ],
)
def test_a_type_is_written_without_its_modules(annotation, read):
    """The same on every Python: a model's version is made of it."""
    assert type_name(annotation) == read
