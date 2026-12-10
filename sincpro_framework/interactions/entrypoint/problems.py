"""What the interactions a bus registered declare that will hurt — read at startup, one
sentence each.

    find_problems(sales)  ->  ["sales.Room expires and writes no release: ..."]
"""

from typing import TYPE_CHECKING

from sincpro_framework.interactions.entrypoint.interaction import Interaction

if TYPE_CHECKING:
    from sincpro_framework.use_bus import UseFramework


def registered(bus: "UseFramework") -> list[type[Interaction]]:
    """Every interaction class `bus` answers, in the order it registered them."""
    found: list[type[Interaction]] = []
    for handler in bus.app_service_handlers().values():
        if issubclass(handler, Interaction) and handler not in found:
            found.append(handler)
    return found


def find_problems(bus: "UseFramework") -> list[str]:
    """What the interactions `bus` registered declare that will hurt, one sentence each.

    - `expires` without a `release`: the sweep drops the entry, and whatever the interaction
      holds outside it — seats, stock, a payment — is never given back.
    - A public method that takes an interaction's call but is not marked
      `@<bus>.interaction.operation`: no client can call it.
    """
    problems: list[str] = []
    for interaction in registered(bus):
        declaration = interaction.declaration
        if declaration.expires is not None and declaration.step_named("release") is None:
            problems.append(
                f"{bus.name}.{interaction.__name__} expires and writes no release: the sweep "
                "drops it, and what it holds outside the store is never given back"
            )
        for member in declaration.unmarked:
            problems.append(
                f"{bus.name}.{interaction.__name__}.{member} takes an interaction's call but is "
                f"no operation: mark it @{bus.name}.interaction.operation, or it is a method "
                "only the class calls"
            )
    return problems
