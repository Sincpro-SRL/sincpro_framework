"""Whether a value changed since a copy of it was taken, inside as much as by assignment: what a
store compares before it writes, and what a record that tracks its changes compares to tell them.
"""

from sincpro_framework.common.changes.inside import can_change_inside, differs

__all__ = [
    "can_change_inside",
    "differs",
]
