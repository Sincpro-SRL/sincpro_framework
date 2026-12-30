"""An object by the text that names it, as a command, a manifest and another process say it."""

import importlib
from typing import Any

from sincpro_framework import exceptions


class NamesNoObject(exceptions.ProgrammingError):
    """A text that is not `module:name`: nothing was imported."""


def imported_object(name: str) -> Any:
    """The object `module:name` names, its module imported.

    imported_object("billing.framework:billing")   ->  the `billing` bus
    imported_object("billing.framework")
        ->  NamesNoObject: 'billing.framework' names no object: write it as module:name
    """
    module, _, attribute = name.partition(":")
    if not module or not attribute:
        raise NamesNoObject(f"{name!r} names no object: write it as module:name")
    return getattr(importlib.import_module(module), attribute)
