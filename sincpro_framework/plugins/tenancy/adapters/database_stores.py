"""Tenancy's ports on a database — the tenant catalog and the memberships — each on a template
table the project declares (`tenant_table`, `membership_table`),
proven by the same contract as the ones in memory.

    DatabaseTenantCatalog(database, tenant_table("tenant", metadata))
    DatabaseMemberships(database, membership_table("tenant_membership", metadata))

Context: they read and write the catalog itself, a shared table — never through the tenant
filter, which would narrow the list of tenants to the one asking.
"""

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Table, delete, select, update
from sqlalchemy.dialects import postgresql, sqlite

from sincpro_framework.common.serialization import values_of
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.database import Database
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.stored_moments import (
    stored_moment,
)
from sincpro_framework.plugins.tenancy.domain.catalog import (
    Tenant,
    TenantCatalog,
    TenantStatus,
)
from sincpro_framework.plugins.tenancy.domain.memberships import Membership, Memberships


def _upsert(
    database: Database,
    table: Table,
    values: dict[str, Any],
    keys: list[str],
    insert_only: tuple[str, ...] = (),
) -> None:
    """One row written whole: inserted, or its other columns replaced when its key is held —
    `insert_only` kept as the first write left them.

    Context: Postgres and SQLite settle a race in one `ON CONFLICT`; another engine updates and
    inserts only when nothing was updated.
    """
    changed = {
        name: value
        for name, value in values.items()
        if name not in keys and name not in insert_only
    }
    dialect = database.engine.dialect.name
    with database.session() as session:
        if dialect in ("postgresql", "sqlite"):
            insert = (postgresql if dialect == "postgresql" else sqlite).insert(table)
            statement = insert.values(**values)
            statement = (
                statement.on_conflict_do_update(index_elements=keys, set_=changed)
                if changed
                else statement.on_conflict_do_nothing(index_elements=keys)
            )
            session.execute(statement)
            return
        held = [table.c[name] == values[name] for name in keys]
        found = session.execute(
            select(*(table.c[name] for name in keys)).where(*held)
        ).first()
        if found is None:
            session.execute(table.insert().values(**values))
        elif changed:
            session.execute(update(table).where(*held).values(**changed))


class DatabaseTenantCatalog(TenantCatalog):
    """The tenants in `table`."""

    def __init__(self, database: Database, table: Table) -> None:
        self.database = database
        self.table = table

    @staticmethod
    def _tenant(row: Any) -> Tenant:
        return Tenant(
            row.id,
            row.name,
            TenantStatus(row.status),
            row.parent,
            json.loads(row.placement),
            json.loads(row.settings),
        )

    def get(self, tenant_id: str) -> Tenant | None:
        with self.database.session() as session:
            row = session.execute(
                select(self.table).where(self.table.c.id == tenant_id)
            ).first()
        return None if row is None else self._tenant(row)

    def ids(self, status: TenantStatus = TenantStatus.ACTIVE) -> list[str]:
        with self.database.session() as session:
            return list(
                session.scalars(
                    select(self.table.c.id)
                    .where(self.table.c.status == status.value)
                    .order_by(self.table.c.id)
                )
            )

    def children(self, tenant_id: str) -> list[str]:
        with self.database.session() as session:
            return list(
                session.scalars(
                    select(self.table.c.id)
                    .where(self.table.c.parent == tenant_id)
                    .order_by(self.table.c.id)
                )
            )

    def descendants(self, tenant_id: str) -> list[Tenant]:
        """Context: the whole subtree in one statement — a recursive CTE; `UNION` ends a cycle
        written by mistake instead of walking it forever."""
        child = self.table.alias("child")
        tree = (
            select(self.table.c.id)
            .where(self.table.c.parent == tenant_id)
            .cte("tree", recursive=True)
        )
        tree = tree.union(select(child.c.id).where(child.c.parent == tree.c.id))
        with self.database.session() as session:
            rows = session.execute(
                select(self.table)
                .where(self.table.c.id.in_(select(tree.c.id)), self.table.c.id != tenant_id)
                .order_by(self.table.c.id)
            ).all()
        return [self._tenant(row) for row in rows]

    def put(self, tenant: Tenant) -> None:
        """Adds the tenant, or replaces the one of the same id — a status change included."""
        _upsert(
            self.database,
            self.table,
            {
                "id": tenant.id,
                "name": tenant.name,
                "status": tenant.status.value,
                "parent": tenant.parent,
                "placement": json.dumps(values_of(dict(tenant.placement)), sort_keys=True),
                "settings": json.dumps(values_of(dict(tenant.settings)), sort_keys=True),
                "created_at": stored_moment(datetime.now(UTC)),
            },
            ["id"],
            insert_only=("created_at",),
        )


class DatabaseMemberships(Memberships):
    """Who belongs to which tenant, in `table`."""

    def __init__(self, database: Database, table: Table) -> None:
        self.database = database
        self.table = table

    def tenants_of(self, subject: str) -> Mapping[str, Membership]:
        with self.database.session() as session:
            rows = session.execute(
                select(self.table).where(self.table.c.subject == subject)
            ).all()
        return {row.tenant: Membership(row.tenant, row.role) for row in rows}

    def members_of(self, tenant: str) -> dict[str, str | None]:
        """Every subject of `tenant`, with its role."""
        with self.database.session() as session:
            rows = session.execute(
                select(self.table).where(self.table.c.tenant == tenant)
            ).all()
        return {row.subject: row.role for row in rows}

    def join(self, subject: str, tenant: str, role: str | None = None) -> None:
        """Makes `subject` a member of `tenant`, with `role` — replacing the role it had there."""
        _upsert(
            self.database,
            self.table,
            {"subject": subject, "tenant": tenant, "role": role},
            ["subject", "tenant"],
        )

    def leave(self, subject: str, tenant: str) -> None:
        """Takes `subject` out of `tenant`."""
        with self.database.session() as session:
            session.execute(
                delete(self.table).where(
                    self.table.c.subject == subject, self.table.c.tenant == tenant
                )
            )
