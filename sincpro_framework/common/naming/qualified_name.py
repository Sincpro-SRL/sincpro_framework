"""Where a class or a function is defined, as one text."""

from typing import Any


def qualified_name(item: Any) -> str:
    """The module and the name in it of a class or a function; those of its class for an instance.

        qualified_name(Invoice)           ->  "billing.domain.invoice.Invoice"
        qualified_name(Invoice.Line)      ->  "billing.domain.invoice.Invoice.Line"
        qualified_name(NotifyOwner())     ->  "billing.hooks.NotifyOwner"

    Two classes of one name in two modules are told apart by it, and it is the same in every process
    that runs the code.
    """
    named = item if hasattr(item, "__qualname__") else type(item)
    return f"{named.__module__}.{named.__qualname__}"
