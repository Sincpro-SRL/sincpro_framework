"""The tables a project declares, one file per kind — what the framework's conventions need.

    entity.py          entity_table, entity_columns         every Entity
    audit.py           audit_columns                        AuditedMixin
    archive.py         archive_columns                      ArchivableMixin
    events.py          event_table, event_columns           the context's domain events
    external_keys.py   external_key_table                   the names other systems give records
    numbering.py       numbering_table                      gapless numbers
    idempotency.py     idempotency_table                    a write run exactly once
    key_value.py       key_value_table                      what the replicas of a service share
    properties.py      properties_column, slot_field        the slot an extensible entity reserves

Declared by the project, in its own metadata and migrations, like any other table; mapped with
`map_aggregates` and `map_events`. The tables of a plugin are in the plugin: `plugins.auth`,
`plugins.tenancy`, `plugins.conversations`, `plugins.runtime_use_cases`.
"""

from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table.archive import (
    archive_columns,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table.audit import (
    audit_columns,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table.entity import (
    entity_columns,
    entity_table,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table.events import (
    event_columns,
    event_table,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table.external_keys import (
    external_key_table,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table.idempotency import (
    idempotency_table,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table.key_value import (
    key_value_table,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table.numbering import (
    numbering_table,
)
from sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table.properties import (
    SlotType,
    properties_column,
    slot_field,
)

__all__ = [
    "SlotType",
    "archive_columns",
    "audit_columns",
    "entity_columns",
    "entity_table",
    "event_columns",
    "event_table",
    "external_key_table",
    "idempotency_table",
    "key_value_table",
    "numbering_table",
    "properties_column",
    "slot_field",
]
