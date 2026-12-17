"""The caller's session moved to another of its tenants — the use case behind the built-in
`SwitchTenant` and `self.tenancy.switch_session(...)`: the company switcher of a product where one
person works in several.

    switched(resolution, issuer, "globex")      ->  "acme", the tenant it worked in

Context: `with_tenant` changes the tenant of a block; this one changes the session, so it holds
from the caller's next call on — the one in play ends in the tenant it began. Judged here as any
tenant a caller names — its memberships, and the catalog: a session is never left in a tenant
nobody serves —, then by the sessions' own memberships.
"""

from sincpro_framework.context import use_context
from sincpro_framework.tenancy.adapters.identity import session_in_play
from sincpro_framework.tenancy.domain import exceptions
from sincpro_framework.tenancy.domain.sessions import TenantSessions
from sincpro_framework.tenancy.services.resolution import Resolution


def switched(
    resolution: Resolution, sessions: TenantSessions | None, tenant: str
) -> str | None:
    """The session in play moved to `tenant`; answers the tenant it worked in until now."""
    if sessions is None:
        raise exceptions.ProgrammingError(
            "switching a session's tenant is the sessions' to do — Tenancy(sessions=issuer)"
        )
    session, subject, previous = session_in_play()
    if not resolution.allows(use_context(), tenant):
        raise exceptions.TenantNotAllowed(f"{subject} may not work in the tenant {tenant!r}")
    sessions.switch_tenant(session, subject, tenant)
    return previous
