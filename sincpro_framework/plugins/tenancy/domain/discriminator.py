"""How an aggregate is partitioned by tenant: the tenant discriminator, Hibernate's name for the
field that tells one tenant's rows from another's.

    TenantDiscriminator("tenant_id")                         every row belongs to one tenant
    TenantDiscriminator("company_id", Shared.WHEN_EMPTY)     an empty company is everyone's
    TenantDiscriminator("tenant_id", Shared.READ_ONLY_WHEN_EMPTY)   read by all, written by none
    TenantDiscriminator("company_id", read_by_branches=True) a company's rows read in its branches
    TenantDiscriminator("tenant_id", criteria=seen_by)       a rule of the project's own

Context: nothing is partitioned by convention — an aggregate is partitioned because it was
declared (`tenancy.discriminator(...)`) or inherits `TenantOwnedMixin`.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from sincpro_framework.ddd.criteria import Condition, Criteria, Operator

if TYPE_CHECKING:
    from sincpro_framework.plugins.tenancy.domain.tenant_context import TenantContext


class Shared(StrEnum):
    """Whether a row with no tenant is everyone's — and who may write it."""

    NEVER = "never"
    WHEN_EMPTY = "when_empty"
    """Odoo's `company_id = False`: every tenant reads it and writes it — master data an ERP's
    companies share."""
    READ_ONLY_WHEN_EMPTY = "read_only_when_empty"
    """Every tenant reads it; it is written only across tenants (`without_tenant`), or with no
    tenant named (`WhenMissing.SHARED`) — a platform's catalog no customer may change."""


class WhenMissing(StrEnum):
    """What an isolated use case does when the execution names no tenant — auth's `WhenDenied`,
    for tenants."""

    RAISE = "raise"
    """`TenantRequired`."""
    SKIP = "skip"
    """The use case does not run and answers `None`. A use case only: a block cannot skip its
    own body."""
    SHARED = "shared"
    """Only what belongs to no tenant is read, and a new record belongs to none."""


class WhenUndeclared(StrEnum):
    """What a bus does with a use case that declares nothing about tenants — chosen where
    tenancy is put on it: `tenancy.on(billing, when_undeclared=WhenUndeclared.ISOLATE)`. What a use
    case declares, or a block it opens, always wins."""

    ISOLATE = "isolate"
    """The default — isolated: reads narrowed to its tenants, new records stamped. With no
    tenant it runs until it touches something partitioned — then `TenantRequired`: what a person
    or an agent forgets to declare stays inside its tenant."""
    WARN = "warn"
    """Run as written; reading or writing something partitioned without having decided is
    logged once per use case and aggregate — a service adopting tenancy finds what it left
    undecided."""
    IGNORE = "ignore"
    """Run as written, nothing said."""


@dataclass(frozen=True)
class TenantDiscriminator:
    """The field of an aggregate that names its tenant."""

    field: str = "tenant_id"
    shared: Shared = Shared.NEVER
    criteria: "Callable[[TenantContext], Criteria] | None" = None
    """A rule of the project's own in place of `field IN selected`; writes are judged by it."""
    empty: Any = None
    """What the field holds for no tenant — `None`, or `""` for a column that is never NULL."""
    read_by_branches: bool = False
    """Whether a record of a tenant is read by the tenants under it — a company's chart of
    accounts in its branches, Odoo's `parent_of` —, written only by its own."""
    mutable: bool = False
    """Whether a stored record may change tenant inside an isolation that selects both — an
    ERP moving a record between its companies. Otherwise it moves only across tenants."""
    refers_across: tuple[str, ...] = ()
    """The fields that may name a record of another tenant — an inter-company link, the purchase
    that names the sale it came from. Every other `EntityID[X]` of a partitioned X names a
    record its tenant reaches."""

    def unowned(self) -> Condition:
        """The condition a record of no tenant answers — its field empty, as this discriminator
        says empty is.

            TenantDiscriminator("tenant_id").unowned()          ->  tenant_id IS NULL
            TenantDiscriminator("scope", empty="").unowned()    ->  scope = ''
        """
        if self.empty is None:
            return Condition(field=self.field, operator=Operator.IS_NULL, value=True)
        return Condition(field=self.field, value=self.empty)

    def __str__(self) -> str:
        """How it partitions, as `Tenancy.describe()` says it.

        str(TenantDiscriminator("company_id", Shared.WHEN_EMPTY, read_by_branches=True))
            ->  "company_id, shared when empty, read by branches"
        """
        said = [self.field if self.criteria is None else f"{self.field}, a rule of its own"]
        if self.shared is not Shared.NEVER:
            said.append(
                "shared when empty"
                if self.shared is Shared.WHEN_EMPTY
                else "shared read-only when empty"
            )
        if self.read_by_branches:
            said.append("read by branches")
        if self.mutable:
            said.append("mutable")
        if self.refers_across:
            said.append(f"refers across by {', '.join(self.refers_across)}")
        return ", ".join(said)
