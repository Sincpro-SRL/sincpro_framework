"""Where a member's sessions in one tenant are signed out — the port tenancy asks when a member
leaves a tenant. Auth's `TokenIssuer` answers it: `Tenancy(sessions=issuer)`.

    tenancy.leave("user:ana", "globex")
        ->  memberships.leave("user:ana", "globex"); sessions.revoke_subject("user:ana", tenant="globex")
"""

from typing import Protocol


class TenantSessions(Protocol):
    """The sessions of a subject, signed out of one tenant."""

    def revoke_subject(self, subject: str, tenant: str | None = None) -> None:
        """Every session of `subject` working in `tenant` ended now."""
        ...
