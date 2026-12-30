"""What a `Tenancy` says about itself — for an admin screen, an audit, an agent writing code: the
buses it is on, what each use case declared or gets, what each aggregate is partitioned by, and
how a caller's tenant is identified and judged. Read without building a bus.

    tenancy.describe()
        ->  TenancyDescription(
                buses={"billing": WhenUndeclared.ISOLATE},
                use_cases={"billing.CommandIssueInvoice": "isolated",
                           "billing.QueryCurrencies": "undeclared: isolated by the bus"},
                partitioned={"Invoice": "company_id, read by branches"}, ...)
"""

from sincpro_framework.plugins.tenancy.domain.discriminator import WhenUndeclared
from sincpro_framework.sincpro_abstractions import DataTransferObject


class TenancyDescription(DataTransferObject):
    """What `Tenancy.describe()` answers."""

    buses: dict[str, WhenUndeclared] = {}
    """Each bus it is on, with what a use case that declares nothing gets there."""
    use_cases: dict[str, str] = {}
    """Each use case of those buses, by its registered name: what it declared, or what it gets
    declaring nothing."""
    partitioned: dict[str, str] = {}
    """Each aggregate declared partitioned, by its name: its field and what else it says. Every
    `TenantOwnedMixin` aggregate is partitioned by `tenant_id` besides."""
    shared: list[str] = []
    """The aggregates every tenant reads, though a class they inherit is partitioned."""
    identifiers: list[str] = []
    """Where the tenant comes from when the context names none, in order."""
    memberships: str | None = None
    """What judges the tenants a caller names — `None`: a caller's tenant is taken as it came."""
    catalog: str | None = None
    hierarchy: bool = False
    cross_tenant: bool = False
    """Whether someone may work in any tenant — auth's to answer, call by call."""
    publisher: str | None = None
