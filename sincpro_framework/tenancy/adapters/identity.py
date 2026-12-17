"""The tenants a caller may name, as the credential auth verified says — auth's `Identity` read as
tenancy's `Memberships`: a token issued for a tenant reaches that tenant, a token of no tenant
reaches none.

    Tenancy(memberships=IdentityMemberships())                       the token's own tenant
    Tenancy(memberships=IdentityMemberships(claim="organization"))   and the tenants a claim lists

Context: auth already acts in the token's tenant (`ClaimMapping(tenant="org_id")`) and refuses
another named for it; with these memberships the token is also the only word on which tenants a
caller of no tenant may name — a request whose token carries no company names none, and, with
`WhenUndeclared.ISOLATE`, reads nothing partitioned. Only the identity in play answers for itself:
a subject the call names that is not the identity's — a service acting for a person — reaches
nothing through it; `cross_tenant` says who works in any tenant.
"""

from collections.abc import Mapping
from typing import Any

from sincpro_framework.auth import security
from sincpro_framework.tenancy.domain import exceptions
from sincpro_framework.tenancy.domain.memberships import Membership, Memberships


def session_in_play() -> tuple[str, str, str | None]:
    """The session of the call in play, its subject and the tenant it works in —
    `TenantNotAllowed` for a credential that opens none: an API key, a service's token."""
    identity = security.identity
    if identity.session is None:
        raise exceptions.TenantNotAllowed(
            "this credential has no session to move to another tenant: sign in to have one"
        )
    return identity.session, identity.subject, identity.tenant


class IdentityMemberships(Memberships):
    """Memberships read from the verified identity of the call in play — nothing stored, nothing
    administered here."""

    def __init__(self, claim: str | None = None) -> None:
        """`claim`, a path into the identity's claims (`organization`, `realm_access.groups`)
        listing more tenants it reaches — ids, or a mapping keyed by them —, read beside its own
        tenant."""
        self.claim = claim

    def tenants_of(self, subject: str) -> Mapping[str, Membership]:
        """The identity's tenant and the ones its claim lists — none for another subject, or an
        anonymous call."""
        identity = security.identity
        if identity.is_anonymous or identity.subject != subject:
            return {}
        named = [identity.tenant] if identity.tenant else []
        if self.claim is not None:
            listed: Any = identity.claims
            for step in self.claim.split("."):
                listed = listed.get(step) if isinstance(listed, Mapping) else None
            if isinstance(listed, str):
                listed = [listed]
            named += [str(one) for one in listed or () if one]
        return {one: Membership(one) for one in dict.fromkeys(named)}
