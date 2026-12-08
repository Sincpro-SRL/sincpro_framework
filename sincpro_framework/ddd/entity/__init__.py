"""`sincpro_framework.ddd.entity` — what an aggregate is: `Entity`, `AuditedMixin`,
`ArchivableMixin`, `ChatterMixin`, `EventSourcedMixin`, `EntityID`, `EntityKey`, `Reference`,
`new_entity_id`, `utc_now`, `uuid7`.

    from sincpro_framework.ddd.entity import Entity, AuditedMixin

One import for the whole story; `entity.py`, `mixins/audited.py`, `mixins/archivable.py` and
`mixins/chatter.py` are how it is organized underneath, not something a caller needs to know.
What an aggregate records — `DomainEvent`, and `ChangeTrackingMixin` with its `EntityUpdated` —
is
`sincpro_framework.ddd.events`, which builds on this package and never the other way round.
"""

from sincpro_framework.common.ids import new_entity_id, uuid7
from sincpro_framework.ddd.entity.entity import (
    RECORDED,
    Entity,
    json_serializer,
    utc_now,
)
from sincpro_framework.ddd.entity.entity_id import EntityID, EntityKey, Reference
from sincpro_framework.ddd.entity.entity_ref import EntityRef
from sincpro_framework.ddd.entity.mixins.archivable import ArchivableMixin
from sincpro_framework.ddd.entity.mixins.audited import AuditedMixin
from sincpro_framework.ddd.entity.mixins.chatter import ChatterMixin
from sincpro_framework.ddd.entity.mixins.event_sourced import EventSourcedMixin

__all__ = [
    "RECORDED",
    "ArchivableMixin",
    "AuditedMixin",
    "ChatterMixin",
    "EventSourcedMixin",
    "Entity",
    "EntityID",
    "EntityKey",
    "EntityRef",
    "Reference",
    "json_serializer",
    "new_entity_id",
    "utc_now",
    "uuid7",
]
