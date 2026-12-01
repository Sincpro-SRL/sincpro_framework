"""Each tenant's own stores — its database, its schema, its Odoo — migrated tenant by tenant:
what the command line drives, and what one tenant's run answers.

    tenants = tenancy.migrations(migrations_of)            # tenancy answers one
    tenants.upgrade()        ->  {"acme": TenantMigration("acme", applied=(Step(...),)), ...}
    command_line(migrations, tenants=tenants)              # --tenant acme, --every-tenant

Context: the migrations of one tenant are a `Migrations` like any other; the orchestrator knows
nothing of tenants. Tenancy lists them and runs each in its own tenant context; this is the
contract between the two.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from sincpro_framework.data_layer.migrations.domain.status import MigrationStatus
from sincpro_framework.data_layer.migrations.domain.step import Step


@dataclass(frozen=True)
class TenantMigration:
    """What one tenant's run answered: the steps it applied, where its stores stand, or why it
    stopped — the other tenants went on.

        TenantMigration("acme", applied=(Step("0192…b7", message="add due_date"),))
        TenantMigration("globex", failure=MigrationRefused("billing/main is dirty: …"))
    """

    tenant: str
    applied: tuple[Step, ...] = ()
    """The steps this run applied, in order."""
    status: MigrationStatus | None = None
    """Where its stores stand, when that was asked."""
    failure: Exception | None = None
    """Why it stopped: refused, a step that failed, a store it could not reach."""


class TenantMigrations(Protocol):
    """The migrations of every tenant, run tenant by tenant — what `command_line(tenants=...)`
    drives; `Tenancy.migrations(migrations_of)` answers one."""

    def upgrade(
        self,
        to: str | None = None,
        tenants: Sequence[str] | None = None,
        concurrency: int = 1,
    ) -> dict[str, TenantMigration]:
        """Each tenant's stores moved forward — the ones named, else every active one —
        `concurrency` at a time; one that stops never stops the others."""
        ...

    def status(self, tenants: Sequence[str] | None = None) -> dict[str, TenantMigration]:
        """Where each tenant's stores stand — the ones named, else every active one."""
        ...
