"""What the interactions a bus registered declare that will hurt — read at startup, one
sentence each.

    find_problems(sales)  ->  ["sales.Room expires and writes no release: ..."]
"""

from typing import TYPE_CHECKING

from sincpro_framework.context import ContextStore, StoreSection, use_context
from sincpro_framework.context.entrypoint.resolution import process_store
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

    - Saved in this process's memory because no store was set: a restart loses every open
      interaction, and another replica never sees it.
    - `expires` without a `release`: the sweep drops the entry, and whatever the interaction
      holds outside it — seats, stock, a payment — is never given back.
    - `expires` past the lifetime of the store's entries (`entry_ttl`): the entry is gone
      before its deadline, and its `release` never runs.
    - A public method that takes an interaction's call but is not marked
      `@<bus>.interaction.operation`: no client can call it.
    """
    problems: list[str] = []
    interactions = registered(bus)
    store = bus.store(StoreSection.INTERACTIONS)
    nothing_set = use_context().root.get(ContextStore) is None and store is process_store(
        StoreSection.INTERACTIONS
    )
    if interactions and nothing_set:
        problems.append(
            f"{bus.name}'s interactions are saved in this process's memory: a restart loses "
            "every open one and another replica never sees it — store_context_in(store), or "
            "store_context_in(store, interactions=…) for a store of their own"
        )
    for interaction in interactions:
        declaration = interaction.declaration
        if declaration.expires is not None and declaration.step_named("release") is None:
            problems.append(
                f"{bus.name}.{interaction.__name__} expires and writes no release: the sweep "
                "drops it, and what it holds outside the store is never given back"
            )
        lifetime = store.entry_ttl
        if (
            declaration.expires is not None
            and lifetime is not None
            and declaration.expires > lifetime
        ):
            problems.append(
                f"{bus.name}.{interaction.__name__} expires after {declaration.expires} but its "
                f"store forgets an entry {lifetime} after its last write: it is gone before its "
                "deadline and its release never runs — give the interactions a store with a "
                "longer entry_ttl (store_context_in(store, interactions=KeyValueContexts(…, "
                "entry_ttl=…)))"
            )
        for member in declaration.unmarked:
            problems.append(
                f"{bus.name}.{interaction.__name__}.{member} takes an interaction's call but is "
                f"no operation: mark it @{bus.name}.interaction.operation, or it is a method "
                "only the class calls"
            )
    return problems
