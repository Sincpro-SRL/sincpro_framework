"""What the tenant a credential comes with means — the one it works in, or the one it starts in.

    Tenancy(memberships=m)                                          FIXED
    Tenancy(memberships=m, identity_tenant=IdentityTenant.DEFAULT)  a person of several companies
    Tenancy(memberships=m, identity_tenant=lambda who: (
        IdentityTenant.FIXED if who.client == "partner-app" else IdentityTenant.DEFAULT))

Context: a token an identity provider issues for an organization holds its roles there and is asked
anew to work in another (Auth0, WorkOS): `FIXED`. A product whose person moves between companies
with one sign-in — a selector, one company per browser tab — reads the tenant as where they start:
`DEFAULT`, every other one judged by the memberships.
"""

from collections.abc import Callable
from enum import StrEnum

from sincpro_framework.plugins.auth import Identity


class IdentityTenant(StrEnum):
    """What the tenant of a verified identity says."""

    FIXED = "fixed"
    """The only one its calls work in: another named by the caller is refused, and one its person
    chose elsewhere (`active_tenants`) never moves it."""
    DEFAULT = "default"
    """The one its calls work in unless the caller names another of theirs, or chose one."""


type IdentityTenantPolicy = IdentityTenant | Callable[[Identity], IdentityTenant]
"""One meaning for every credential, or one by who calls."""
