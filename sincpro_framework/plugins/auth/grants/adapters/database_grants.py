"""The roles given and what each tenant is entitled to, on a database, and their tables — declared by the
project in its own metadata and migrations. A tenant of none is stored as `""`.

    DatabaseGrants(database, grant_assignment_table("grant_assignment", metadata),
                   entitlement_table("entitlement", metadata))
"""

from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from typing import Any

from sqlalchemy import Column, DateTime, Index, MetaData, Table, Text, delete, select, update
from sqlalchemy.exc import IntegrityError

from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.database import Database
from sincpro_framework.data_layer.orm.sqlalchemy.infrastructure.stored_moments import (
    read_moment,
    stored_moment,
)
from sincpro_framework.plugins.auth.grants import Assignment, GrantStore


def grant_assignment_table(name: str, metadata: MetaData) -> Table:
    """A role given to a subject in a tenant (`""` for none), until `valid_until` when temporary.

    out     subject · tenant · role (PRIMARY KEY together) · valid_until TIMESTAMP (UTC) NULL
    """
    return Table(
        name,
        metadata,
        Column("subject", Text, primary_key=True),
        Column("tenant", Text, primary_key=True),
        Column("role", Text, primary_key=True),
        Column("valid_until", DateTime, nullable=True),
        Index(f"ix_{name}_holders", "tenant", "role"),
    )


def entitlement_table(name: str, metadata: MetaData) -> Table:
    """What a tenant is entitled to.

    out     tenant · entitlement (PRIMARY KEY together)
    """
    return Table(
        name,
        metadata,
        Column("tenant", Text, primary_key=True),
        Column("entitlement", Text, primary_key=True),
    )


class DatabaseGrants(GrantStore):
    """Assignments in `assignments`, entitlements in `entitlements`."""

    def __init__(
        self,
        database: Database,
        assignments: Table,
        entitlements: Table,
        now: Callable[[], datetime] = partial(datetime.now, UTC),
    ) -> None:
        self.database = database
        self.assignments = assignments
        self.entitlements = entitlements
        self._now = now

    def now(self) -> datetime:
        """The moment an assignment's `valid_until` is judged against."""
        return self._now()

    def _assignment(self, found: Any) -> Assignment:
        return Assignment(
            subject=found.subject,
            tenant=found.tenant or None,
            role=found.role,
            valid_until=read_moment(found.valid_until),
        )

    def assign(self, assignment: Assignment) -> None:
        """An `UPDATE` of its validity when the role was given already, else an `INSERT` — a
        racing insert's row stands."""
        row = self.assignments.c
        tenant = assignment.tenant or ""
        with self.database.session() as session:
            written = session.execute(
                update(self.assignments)
                .where(
                    (row.subject == assignment.subject)
                    & (row.tenant == tenant)
                    & (row.role == assignment.role)
                )
                .values(valid_until=stored_moment(assignment.valid_until))
            )
            if getattr(written, "rowcount", 0) == 0:
                try:
                    with session.begin_nested():
                        session.execute(
                            self.assignments.insert().values(
                                subject=assignment.subject,
                                tenant=tenant,
                                role=assignment.role,
                                valid_until=stored_moment(assignment.valid_until),
                            )
                        )
                except IntegrityError:
                    pass

    def unassign(self, subject: str, tenant: str | None, role: str) -> None:
        """The row deleted — nothing when there was none."""
        row = self.assignments.c
        with self.database.session() as session:
            session.execute(
                delete(self.assignments).where(
                    (row.subject == subject)
                    & (row.tenant == (tenant or ""))
                    & (row.role == role)
                )
            )

    def assignments_of(self, subject: str, tenant: str | None) -> list[Assignment]:
        """The subject's rows in `tenant` — no tenant kept as `""` — ordered by role."""
        row = self.assignments.c
        with self.database.session() as session:
            found = session.execute(
                select(self.assignments)
                .where((row.subject == subject) & (row.tenant == (tenant or "")))
                .order_by(row.role)
            ).all()
        return [self._assignment(one) for one in found]

    def holders(self, role: str, tenant: str | None) -> list[Assignment]:
        """The role's rows in `tenant`, ordered by subject."""
        row = self.assignments.c
        with self.database.session() as session:
            found = session.execute(
                select(self.assignments)
                .where((row.role == role) & (row.tenant == (tenant or "")))
                .order_by(row.subject)
            ).all()
        return [self._assignment(one) for one in found]

    def entitle(self, tenant: str, entitlement: str) -> None:
        """An `INSERT` — a duplicate, refused by the key, is the same entitlement."""
        with self.database.session() as session:
            try:
                with session.begin_nested():
                    session.execute(
                        self.entitlements.insert().values(
                            tenant=tenant, entitlement=entitlement
                        )
                    )
            except IntegrityError:
                pass

    def withdraw(self, tenant: str, entitlement: str) -> None:
        """The row deleted — nothing when there was none."""
        row = self.entitlements.c
        with self.database.session() as session:
            session.execute(
                delete(self.entitlements).where(
                    (row.tenant == tenant) & (row.entitlement == entitlement)
                )
            )

    def entitlements_of(self, tenant: str | None) -> frozenset[str]:
        """The tenant's rows."""
        row = self.entitlements.c
        with self.database.session() as session:
            found = session.execute(
                select(row.entitlement).where(row.tenant == (tenant or ""))
            )
            return frozenset(one.entitlement for one in found)
