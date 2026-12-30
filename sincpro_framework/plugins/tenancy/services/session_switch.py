"""The caller's session moved to another of its tenants — the use case behind the built-in
`SwitchTenant` and `self.tenancy.switch_session(...)`: the company switcher of a product where one
person works in several.

    switched(resolution, issuer, "globex")      ->  "acme", the tenant it worked in

Context: `with_tenant` changes the tenant of a block; this one changes the session, so it holds
from the caller's next call on — the one in play ends in the tenant it began. Judged here as any
tenant a caller names — its memberships, and the catalog: a session is never left in a tenant
nobody serves —, then by the sessions' own memberships.
"""

from typing import Any

from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.plugins.auth import Identity, PermissionDenied, security
from sincpro_framework.plugins.tenancy.adapters.identity import session_in_play
from sincpro_framework.plugins.tenancy.domain import exceptions
from sincpro_framework.plugins.tenancy.domain.active_tenants import ActiveTenants
from sincpro_framework.plugins.tenancy.domain.sessions import TenantSessions
from sincpro_framework.plugins.tenancy.services.resolution import Resolution


def _require_reached(resolution: Resolution, context: Any, subject: str, tenant: str) -> None:
    """`TenantNotAllowed` unless the caller may work in `tenant`."""
    if not resolution.allows(context, tenant):
        raise exceptions.TenantNotAllowed(f"{subject} may not work in the tenant {tenant!r}")


def _chosen(
    resolution: Resolution,
    active_tenants: ActiveTenants,
    context: Any,
    identity: Identity,
    tenant: str,
) -> str | None:
    """`tenant` remembered as the one the caller chose; answers the one before. Refused for a
    credential that works in its own tenant alone: the choice would never be read."""
    subject = context.get(ContextKey.USER_ID) if identity.is_anonymous else identity.subject
    if not subject:
        raise exceptions.TenantNotAllowed("nobody is calling: sign in to choose a tenant")
    fixed = resolution.fixed_tenant(identity)
    if fixed is not None and fixed != tenant:
        raise PermissionDenied.in_other_tenant(subject, fixed, tenant)
    _require_reached(resolution, context, subject, tenant)
    previous = active_tenants.find(subject, identity.session) or identity.tenant
    active_tenants.save(subject, identity.session, tenant)
    return previous


def switched(
    resolution: Resolution, sessions: TenantSessions | None, tenant: str
) -> str | None:
    """The session in play moved to `tenant`; answers the tenant it worked in until now."""
    context = use_context()
    identity = security.identity
    if resolution.active_tenants is not None:
        return _chosen(resolution, resolution.active_tenants, context, identity, tenant)
    if sessions is None:
        raise exceptions.ProgrammingError(
            "a switch is stored somewhere: Tenancy(sessions=issuer), in the sessions of a "
            "TokenIssuer, or Tenancy(active_tenants=KeyValueActiveTenants()), whoever issues "
            "them. With nothing stored, the client names the tenant in each call (tenant_id)"
        )
    session = session_in_play()
    _require_reached(resolution, context, identity.subject, tenant)
    sessions.switch_tenant(session, identity.subject, tenant)
    return identity.tenant
