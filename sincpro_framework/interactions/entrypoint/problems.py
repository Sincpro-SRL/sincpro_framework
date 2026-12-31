"""What the interactions a bus registered declare that will hurt — read at startup, one
sentence each.

    find_interaction_problems(sales)  ->  ["sales.Room.cancel takes an interaction's call but is no ..."]
"""

from typing import TYPE_CHECKING, Any

from sincpro_framework.context import StoreSection
from sincpro_framework.interactions.entrypoint.interaction import Interaction

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext


def registered(bounded_context: "BoundedContext") -> list[type[Interaction[Any]]]:
    """Every interaction class `bounded_context` answers, in the order it registered them."""
    found: list[type[Interaction[Any]]] = []
    for handler in bounded_context.app_service_handlers().values():
        if issubclass(handler, Interaction) and handler not in found:
            found.append(handler)
    return found


def find_interaction_problems(bounded_context: "BoundedContext") -> list[str]:
    """What the interactions `bounded_context` registered declare that will hurt, one sentence
    each.

    - `expires` past the lifetime of the store's entries (`entry_ttl`): the entry is gone
      before its deadline, and its `release` never runs.
    - A public method that takes an interaction's call but is not marked
      `@<bounded context>.interaction.operation`: no client can call it.

    Context: living in process memory, and expiring with no `release`, are choices, not
    problems — the state lives as long as the process, and `release` gives back only what an
    interaction holds outside its state.
    """
    problems: list[str] = []
    interactions = registered(bounded_context)
    store = bounded_context.store(StoreSection.INTERACTIONS)
    for interaction in interactions:
        declaration = interaction.declaration
        lifetime = store.entry_ttl
        if (
            declaration.expires is not None
            and lifetime is not None
            and declaration.expires > lifetime
        ):
            problems.append(
                f"{bounded_context.name}.{interaction.__name__} expires after {declaration.expires} but its "
                f"store forgets an entry {lifetime} after its last write: it is gone before its "
                "deadline and its release never runs — give the interactions a store with a "
                "longer entry_ttl (store_context_in(store, interactions=KeyValueContexts(…, "
                "entry_ttl=…)))"
            )
        for member in declaration.unmarked:
            problems.append(
                f"{bounded_context.name}.{interaction.__name__}.{member} takes an interaction's call but is "
                f"no operation: mark it @{bounded_context.name}.interaction.operation, or it is a method "
                "only the class calls"
            )
    return problems
