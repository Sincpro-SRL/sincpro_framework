"""The domain events a service's database stored, read straight from its event tables.

events_under("registering-ana", "billing", connection)
    ->  [StoredEvent(database="billing", name="billing.account.v1.opened", …)]
"""

from sqlalchemy import Connection, MetaData, inspect, select, true

from sincpro_framework.test_environment.domain.messages import StoredEvent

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
    correlation_id: str | None, name: str, connection: Connection
) -> list[StoredEvent]:
    """Every event the database of `connection` stored under `correlation_id`, in each of its event tables — found
    by their columns —, each table's in the order they were stored. `name` is what the caller
    calls the database; without a `correlation_id`, every one it holds."""
    inspector = inspect(connection)
    tables = [
        table
        for table in inspector.get_table_names()
        if EVENT_COLUMNS <= {column["name"] for column in inspector.get_columns(table)}
    ]
    if not tables:
        return []
    reflected = MetaData()
    reflected.reflect(connection, only=tables)
    found: list[StoredEvent] = []
    # By name: reflecting a table brings those its foreign keys point at.
    for table in (reflected.tables[one] for one in tables):
        rows = connection.execute(
            select(table)
            .where(
                true() if correlation_id is None else table.c.correlation_id == correlation_id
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
