"""Each tenant's own stores migrated in its own tenant context — the use case behind
`tenancy.migrations(migrations_of)`, for the silo and bridge modes: a database or an Odoo per
tenant.

    tenants = tenancy.migrations(lambda tenant: billing_migrations(databases.of(tenant.id)))
    tenants.upgrade()                                         every active tenant, to the last step
    tenants.upgrade(tenants=["nuevo"], status=TenantStatus.PROVISIONING)     setting one up
    tenants.status()                                          where each one stands

Context: a tenant that stops — refused because its store is dirty or ahead, a step that failed,
a database it could not reach, a tenant not served in that status — is that tenant's answer,
logged; the others go on. A `ProgrammingError` of the code is the same in every tenant: no
tenant starts after it.
"""

from collections.abc import Callable, Sequence

from sincpro_framework.context import use_context
from sincpro_framework.data_layer.migrations import Migrations, TenantMigration
from sincpro_framework.plugins.tenancy.domain import exceptions
from sincpro_framework.plugins.tenancy.domain.catalog import Tenant, TenantStatus
from sincpro_framework.plugins.tenancy.domain.tenant_context import TenantContext
from sincpro_framework.plugins.tenancy.services import fan_out
from sincpro_framework.plugins.tenancy.services.resolution import Resolution
from sincpro_framework.sincpro_logger import logger


class MigrationsPerTenant:
    """The `Migrations` of each tenant — `migrations_of(tenant)` builds them on its own stores —
    run tenant by tenant, each in its tenant context: the `TenantMigrations` a command line
    drives."""

    def __init__(
        self, resolution: Resolution, migrations_of: Callable[[Tenant], Migrations]
    ) -> None:
        self.resolution = resolution
        self.migrations_of = migrations_of

    def _asked(
        self,
        ask: Callable[[str, Migrations], TenantMigration],
        tenants: Sequence[str] | None,
        concurrency: int,
        status: TenantStatus,
    ) -> dict[str, TenantMigration]:
        """Every tenant's `Migrations` built and asked, in its tenant context; what stopped one
        is its answer.

        1. The tenants named, else the catalog's in `status`.
        2. Each run: the tenant it is in as the catalog knows it — only its id, with no
           catalog —, its migrations built and asked; refused — a dirty or ahead store, the
           tenant's own state — is its answer.
        3. What failed — a step, a store it could not reach, entering the tenant — is its
           answer too, logged as it ended.
        Final: a `ProgrammingError` of the code raised — the same in every tenant.
        """
        names = fan_out.tenants_to_run(self.resolution, tenants, status)

        def run() -> TenantMigration:
            context = use_context()
            active = TenantContext.of(context).active or ""
            tenant = self.resolution.record_of(context, active) or Tenant(active)
            try:
                return ask(tenant.id, self.migrations_of(tenant))
            except exceptions.MigrationRefused as refused:
                logger.warning(
                    "a tenant's migration was refused", tenant=tenant.id, reason=str(refused)
                )
                return TenantMigration(tenant.id, failure=refused)

        answers, failures = fan_out.ran(self.resolution, run, names, concurrency, status)
        return {
            one: (
                answers[one]
                if one in answers
                else TenantMigration(one, failure=failures[one])
            )
            for one in names
        }

    def upgrade(
        self,
        to: str | None = None,
        tenants: Sequence[str] | None = None,
        concurrency: int = 1,
        status: TenantStatus = TenantStatus.ACTIVE,
    ) -> dict[str, TenantMigration]:
        """Each tenant's stores moved forward — up to `to` when given —: the tenants named, else
        every one of the catalog in `status`, `concurrency` at a time.

            tenants.upgrade()
                ->  {"acme": TenantMigration("acme", applied=(Step("…b7", ...),)),
                     "globex": TenantMigration("globex",
                                               failure=MigrationRefused("billing/main is dirty: …"))}
        """
        return self._asked(
            lambda tenant, migrations: TenantMigration(
                tenant, applied=tuple(migrations.upgrade(to))
            ),
            tenants,
            concurrency,
            status,
        )

    def status(
        self,
        tenants: Sequence[str] | None = None,
        status: TenantStatus = TenantStatus.ACTIVE,
    ) -> dict[str, TenantMigration]:
        """Where each tenant's stores stand — the tenants named, else every one of the catalog in
        `status` —, reading every store once.

            tenants.status()["acme"].status.chains["billing/main"].state   ->  ChainState.BEHIND
        """
        return self._asked(
            lambda tenant, migrations: TenantMigration(tenant, status=migrations.status()),
            tenants,
            1,
            status,
        )
