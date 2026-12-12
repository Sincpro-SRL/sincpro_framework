"""The units of work in play on this thread — any store's — for what must know it runs inside one
without knowing which store opened it.

    with repository.context():           the store's own unit, also set in play here
        billing(CommandIssue(…))         a context hosted elsewhere: `in_a_unit_of_work()` is true,
                                         so its bus warns that the call does not join the unit

Every repository's `context()` adds its unit for the block — the SQL one with its session, the one
in memory with what it puts back — and a call that leaves the process asks, because what runs on
another service never joins a transaction of this one.
"""

from sincpro_framework.common.units.in_play import (
    UnitInPlay,
    in_a_unit_of_work,
    units_in_play,
)

__all__ = [
    "UnitInPlay",
    "in_a_unit_of_work",
    "units_in_play",
]
