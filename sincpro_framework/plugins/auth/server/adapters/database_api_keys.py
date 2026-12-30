"""The API keys on a database, and their table — declared by the project in its own metadata and
migrations, like every other one. A key is stored by its digest, never as it is.

    DatabaseApiKeys(database, api_key_table("api_key", metadata))
"""

import json

from sqlalchemy import Boolean, Column, DateTime, MetaData, Table, Text, select, update

from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.database import Database
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.stored_moments import (
    read_moment,
    stored_moment,
)
from sincpro_framework.plugins.auth.server.domain.resource_server.api_keys import (
    ApiKey,
    ApiKeyStore,
)


def api_key_table(name: str, metadata: MetaData) -> Table:
    """An API key by its digest, who it stands for and what it may do.

    out     digest TEXT PRIMARY KEY · subject · tenant NULL · permissions · scopes (JSON text)
            · revoked BOOLEAN · expires_at TIMESTAMP (UTC) NULL
    """
    return Table(
        name,
        metadata,
        Column("digest", Text, primary_key=True),
        Column("subject", Text, nullable=False),
        Column("tenant", Text, nullable=True),
        Column("permissions", Text, nullable=False),
        Column("scopes", Text, nullable=False),
        Column("revoked", Boolean, nullable=False),
        Column("expires_at", DateTime, nullable=True),
    )


class DatabaseApiKeys(ApiKeyStore):
    """API keys in `table`, by digest."""

    def __init__(self, database: Database, table: Table) -> None:
        self.database = database
        self.table = table

    def find(self, digest: str) -> ApiKey | None:
        """The row of `digest` — `None` when there is none."""
        row = self.table.c
        with self.database.session() as session:
            found = session.execute(select(self.table).where(row.digest == digest)).first()
        if found is None:
            return None
        return ApiKey(
            subject=found.subject,
            tenant=found.tenant,
            permissions=frozenset(json.loads(found.permissions)),
            scopes=frozenset(json.loads(found.scopes)),
            digest=found.digest,
            revoked=bool(found.revoked),
            expires_at=read_moment(found.expires_at),
        )

    def save(self, key: ApiKey) -> None:
        """An `UPDATE` by its digest — an `INSERT` when it is new."""
        values = {
            "subject": key.subject,
            "tenant": key.tenant,
            "permissions": json.dumps(sorted(key.permissions)),
            "scopes": json.dumps(sorted(key.scopes)),
            "revoked": key.revoked,
            "expires_at": stored_moment(key.expires_at),
        }
        with self.database.session() as session:
            written = session.execute(
                update(self.table).where(self.table.c.digest == key.digest).values(**values)
            )
            if getattr(written, "rowcount", 0) == 0:
                session.execute(self.table.insert().values(digest=key.digest, **values))
