"""What a packed program carries of its conditions and computations: read from here, and not from a
source it does not have.

    carry({"shop.sales": WrittenModule.of(source)})     before anything of the project is loaded
    carried_with(function)                              what there is of the module it was written in
"""

from collections.abc import Callable, Mapping
from typing import Any

from sincpro_framework.ddd.criteria.domain.written import WrittenModule

_carried: dict[str, WrittenModule] = {}
"""What this program carries, by the name of each module; empty where the source is at hand."""


def carry(modules: Mapping[str, WrittenModule]) -> None:
    """Read from here the conditions and the formulas of `modules`: their source is not there."""
    _carried.update(modules)


def carried_with(function: Callable[..., Any]) -> WrittenModule | None:
    """What is carried of the module `function` was written in; `None` when nothing is."""
    return _carried.get(getattr(function, "__module__", ""))
