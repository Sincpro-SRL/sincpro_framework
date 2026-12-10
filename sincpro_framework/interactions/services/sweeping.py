"""Give back what expired interactions hold — `release` for each one past its deadline — and fire
the timers that are due: of the owner in play, or of every owner that started one."""

from collections.abc import Callable, Mapping
from datetime import datetime
from functools import partial
from typing import Any

from sincpro_framework.interactions.adapters.entries import InteractionEntries
from sincpro_framework.interactions.domain.declaration import InteractionDeclaration
from sincpro_framework.sincpro_logger import logger


def sweep(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    release: Callable[[str, int], None],
    fire: Callable[[str, Mapping[str, Any]], None],
    now: datetime,
) -> list[str]:
    """The ids of the open interactions swept. Only what `entries`' owner has due by `now` is
    read — its index says when each is due —, the earliest first:

    1. Not expired: each timer due fired through `fire(id, timer)`, the earliest first — a
       timer that fails is left for the next sweep, the others still fired.
    2. Released before — by a client, or an earlier sweep —: dropped, not counted. It was read
       until its deadline.
    3. Open, of a class with a `release`: released through `release(id, version)`, once.
    Final: open, of a class with none: dropped.
    """
    swept: list[str] = []
    releases = declaration.step_named("release") is not None
    for interaction_id, stored in entries.due_by(now):
        if not stored.expired(now):
            for timer in stored.due(now):
                try:
                    fire(interaction_id, timer)
                except Exception as error:
                    logger.warning(
                        f"{declaration.name} {interaction_id}: timer {timer['member']} failed, "
                        f"retried by the next sweep: {error}"
                    )
            continue
        if stored.released:
            entries.delete(interaction_id)
            continue
        if releases:
            release(interaction_id, stored.version)
        else:
            entries.delete(interaction_id)
        swept.append(interaction_id)
    return swept


def sweep_every_owner(
    declaration: InteractionDeclaration,
    entries: InteractionEntries,
    release_as: Callable[[Mapping[str, Any], str, int], None],
    fire_as: Callable[[Mapping[str, Any], str, Mapping[str, Any]], None],
    now: datetime,
) -> list[str]:
    """`sweep` for every owner that holds an interaction of the class, each `release` run as
    that owner (`release_as(owner, id, version)`): a cron with no user in play gives back what
    a user who never came back still holds."""
    swept: list[str] = []
    for owner in entries.owners():
        owned = InteractionEntries(
            entries.store, entries.notices, owner, declaration.owned_by, entries.name
        )
        swept.extend(
            sweep(
                declaration,
                owned,
                partial(release_as, owner),
                partial(fire_as, owner),
                now,
            )
        )
    return swept
