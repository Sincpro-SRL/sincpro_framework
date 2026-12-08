"""What a `DomainEvent` opts into, and what an aggregate opts into to record its changes as one."""

from sincpro_framework.ddd.events.mixins.change_tracking import (
    ChangeTrackingMixin,
    EntityArchived,
    EntityDeleted,
    EntityRestored,
    EntityUpdated,
)
from sincpro_framework.ddd.events.mixins.deliverable import DeliverableEventMixin
from sincpro_framework.ddd.events.mixins.message import MessageEventMixin

__all__ = [
    "ChangeTrackingMixin",
    "DeliverableEventMixin",
    "MessageEventMixin",
    "EntityArchived",
    "EntityDeleted",
    "EntityRestored",
    "EntityUpdated",
]
