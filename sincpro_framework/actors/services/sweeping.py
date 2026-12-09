"""Give back what expired actors hold — `release` for each one past its deadline — and fire
the timers that are due: of the owner in play, or of every owner that started one."""

from collections.abc import Callable, Mapping
from datetime import datetime
from functools import partial
from typing import Any

from sincpro_framework.actors.adapters.entries import ActorEntries
from sincpro_framework.actors.domain.declaration import ActorDeclaration
from sincpro_framework.sincpro_logger import logger


def sweep(
    declaration: ActorDeclaration,
    entries: ActorEntries,
    release: Callable[[str, int], None],
    fire: Callable[[str, Mapping[str, Any]], None],
    now: datetime,
) -> list[str]:
    """The ids of the open actors swept. Each actor of `entries`' owner:

    1. Not expired: each timer due fired through `fire(id, timer)`, the earliest first — a
       timer that fails is left for the next sweep, the others still fired.
    2. Released before — by a client, or an earlier sweep —: dropped, not counted. It was read
       until its deadline.
    3. Open, of a class with a `release`: released through `release(id, version)`, once.
    Final: open, of a class with none: dropped.
    """
    swept: list[str] = []
    releases = declaration.step_named("release") is not None
    for actor_id, stored in entries.stored():
        if not stored.expired(now):
            for timer in stored.due(now):
                try:
                    fire(actor_id, timer)
                except Exception as error:
                    logger.warning(
                        f"{declaration.name} {actor_id}: timer {timer['member']} failed, "
                        f"retried by the next sweep: {error}"
                    )
            continue
        if stored.released:
            entries.delete(actor_id)
            continue
        if releases:
            release(actor_id, stored.version)
        else:
            entries.delete(actor_id)
        swept.append(actor_id)
    return swept


def sweep_every_owner(
    declaration: ActorDeclaration,
    entries: ActorEntries,
    release_as: Callable[[Mapping[str, Any], str, int], None],
    fire_as: Callable[[Mapping[str, Any], str, Mapping[str, Any]], None],
    now: datetime,
) -> list[str]:
    """`sweep` for every owner that started an actor of the class, each `release` run as
    that owner (`release_as(owner, id, version)`): a cron with no user in play gives back what
    a user who never came back still holds."""
    swept: list[str] = []
    for owner in entries.owners():
        owned = ActorEntries(entries.store, owner, declaration.owned_by, entries.name)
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
