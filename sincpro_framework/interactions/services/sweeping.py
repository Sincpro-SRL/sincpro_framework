"""Give back what expired interactions hold: `release` for each one past its deadline."""

from collections.abc import Callable
from datetime import datetime

from sincpro_framework.interactions.adapters.entries import InteractionEntries
from sincpro_framework.interactions.domain.declaration import InteractionDeclaration


def sweep(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    release: Callable[[str, int], None],
    now: datetime,
) -> list[str]:
    """The ids of the open interactions swept. Each expired interaction of the owner in play:

    1. Released before — by a client, or an earlier sweep —: dropped, not counted. It was read
       until its deadline.
    2. Open, of a class with a `release`: released through `release(id, version)`, once.
    Final: open, of a class with none: dropped.
    """
    swept: list[str] = []
    releases = declaration.step_named("release") is not None
    for interaction_id, stored in entries.due(now):
        if stored.released:
            entries.delete(interaction_id)
            continue
        if releases:
            release(interaction_id, stored.version)
        else:
            entries.delete(interaction_id)
        swept.append(interaction_id)
    return swept
