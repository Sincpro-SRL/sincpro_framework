"""The domain events a service's database stored, read straight from its event tables.

events_under("registering-ana", "billing", database)
    ->  [StoredEvent(database="billing", name="billing.account.v1.opened", …)]
"""

from sqlalchemy import MetaData, inspect, select, true

from sincpro_framework.data_layer.orm import Database
from sincpro_framework.testing.domain.messages import StoredEvent

EVENT_COLUMNS = frozenset(
    {
        "id",
        "name",
        "entity_type",
        "entity_id",
        "correlation_id",
        "causation_id",
        "payload",
        "created_at",
    }
)
"""What makes a table an event table (`template_table.event_table`) — every context's own name
for it, found by its columns."""


def events_under(
    correlation_id: str | None, name: str, database: Database
) -> list[StoredEvent]:
    """Every event `database` stored under `correlation_id`, in each of its event tables — found
    by their columns —, each table's in the order they were stored. `name` is what the caller
    calls the database; without a `correlation_id`, every one it holds."""
    inspector = inspect(database.engine)
    tables = [
        table
        for table in inspector.get_table_names()
        if EVENT_COLUMNS <= {column["name"] for column in inspector.get_columns(table)}
    ]
    if not tables:
        return []
    reflected = MetaData()
    reflected.reflect(database.engine, only=tables)
    found: list[StoredEvent] = []
    with database.engine.connect() as connection:
        # By name: reflecting a table brings those its foreign keys point at.
        for table in (reflected.tables[one] for one in tables):
            rows = connection.execute(
                select(table)
                .where(
                    true()
                    if correlation_id is None
                    else table.c.correlation_id == correlation_id
                )
                .order_by(table.c.id)
            ).mappings()
            found.extend(
                StoredEvent(
                    database=name,
                    table=table.name,
                    id=row["id"],
                    name=row["name"],
                    entity_type=row["entity_type"],
                    entity_id=row["entity_id"],
                    correlation_id=row["correlation_id"],
                    causation_id=row["causation_id"],
                    actor=row.get("actor"),
                    created_at=row["created_at"],
                    payload=row["payload"] or {},
                )
                for row in rows
            )
    return found
