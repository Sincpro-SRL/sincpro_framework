"""The table of a key-value store — declared by the project in its metadata and its migrations.

key_value_table("service_state", metadata)        DatabaseKeyValue: what is shared by the replicas of a
                                                   service, whatever writes it
"""

from sqlalchemy import Column, DateTime, LargeBinary, MetaData, Table, Text


def key_value_table(name: str, metadata: MetaData) -> Table:
    """A key, its bytes and when they expire — `NULL` never.

    out     key TEXT PRIMARY KEY · value BLOB · expires_at TIMESTAMP (UTC) NULL
    """
    return Table(
        name,
        metadata,
        Column("key", Text, primary_key=True),
        Column("value", LargeBinary, nullable=False),
        Column("expires_at", DateTime, nullable=True),
    )
