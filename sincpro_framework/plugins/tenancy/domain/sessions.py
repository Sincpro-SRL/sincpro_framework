"""The sessions of the members — the port tenancy asks when a member leaves a tenant, or moves
its session to another. Auth's `TokenIssuer` answers it: `Tenancy(sessions=issuer)`.

    tenancy.leave("user:ana", "globex")
        ->  memberships.leave("user:ana", "globex"); sessions.revoke_subject("user:ana", tenant="globex")
    tenancy.switch_session("globex")
        ->  sessions.switch_tenant("sid_…", "user:ana", "globex")
"""

from typing import Protocol


class TenantSessions(Protocol):
    """The sessions of a subject: signed out of one tenant, moved to another."""

    def revoke_subject(self, subject: str, tenant: str | None = None) -> None:
        """Every session of `subject` working in `tenant` ended now."""
        ...

    def switch_tenant(self, session: str, subject: str, tenant: str) -> None:
        """`session` of `subject` working in `tenant` from its next call on."""
        ...
