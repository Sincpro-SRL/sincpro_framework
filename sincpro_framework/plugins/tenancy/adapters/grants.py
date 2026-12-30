"""Auth's roles read from tenancy's memberships — the role a member holds in a tenant is its role
there, so who belongs where and with which role is written once.

    GrantResolver(catalog, MembershipRoles(memberships))           a member's role, per tenant
    GrantResolver(catalog, MembershipRoles(memberships, tenants))  a branch inherits its company's

Context: auth's `GrantSource` port, answered by tenancy's `Memberships` — the integration lives
here, on tenancy's side; auth knows nothing of tenancy. Inherited roles add up, as role
assignments on a scope do: a role held on a company holds on every branch under it, whatever
membership the subject has there.
"""

from sincpro_framework.plugins.auth.grants import GrantSource, SubjectGrants
from sincpro_framework.plugins.tenancy.domain.catalog import TenantCatalog
from sincpro_framework.plugins.tenancy.domain.memberships import Memberships


class MembershipRoles(GrantSource):
    """The roles of a subject's memberships in a tenant — and, given the catalog, in every
    tenant above it."""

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
        roles: set[str] = set()
        walked: set[str] = set()
        while tenant is not None and tenant not in walked:
            walked.add(tenant)
            membership = held.get(tenant)
            if membership is not None and membership.role:
                roles.add(membership.role)
            tenant = self._above(tenant)
        return SubjectGrants(roles=frozenset(roles))
