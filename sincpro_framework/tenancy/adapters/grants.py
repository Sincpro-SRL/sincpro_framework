"""Auth's roles read from tenancy's memberships — the role a member holds in a tenant is its role
there, so who belongs where and with which role is written once.

    GrantResolver(catalog, MembershipRoles(memberships))           a member's role, per tenant
    GrantResolver(catalog, MembershipRoles(memberships, tenants))  a branch inherits its company's

Context: auth's `GrantSource` port, answered by tenancy's `Memberships` — the integration lives
here, on tenancy's side; auth knows nothing of tenancy.
"""

from sincpro_framework.auth.grants import GrantSource, SubjectGrants
from sincpro_framework.tenancy.domain.catalog import TenantCatalog
from sincpro_framework.tenancy.domain.memberships import Memberships


class MembershipRoles(GrantSource):
    """The role of a subject's membership in a tenant — or, given the catalog, in the nearest
    tenant above it the subject belongs to."""

    def __init__(
        self, memberships: Memberships, catalog: TenantCatalog | None = None
    ) -> None:
        self.memberships = memberships
        self.catalog = catalog

    def _above(self, tenant: str) -> str | None:
        found = None if self.catalog is None else self.catalog.get(tenant)
        return None if found is None else found.parent

    def grants_of(self, subject: str, tenant: str | None) -> SubjectGrants:
        held = self.memberships.tenants_of(subject)
        walked: set[str] = set()
        while tenant is not None and tenant not in walked:
            walked.add(tenant)
            membership = held.get(tenant)
            if membership is not None:
                roles = frozenset({membership.role}) if membership.role else frozenset()
                return SubjectGrants(roles=roles)
            tenant = self._above(tenant)
        return SubjectGrants()
