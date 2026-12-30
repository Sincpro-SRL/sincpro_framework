"""The one order of whatever hangs on one point: hooks, interceptors, error handlers, crons."""

from sincpro_framework.common.ordering.placement import (
    DEFAULT_SEQUENCE,
    Ordered,
    Placement,
    ordered,
)

__all__ = [
    "DEFAULT_SEQUENCE",
    "Ordered",
    "Placement",
    "ordered",
]
