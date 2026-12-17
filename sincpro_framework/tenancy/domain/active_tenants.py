"""The tenant a person chose to work in, remembered between calls — for a client that cannot be
asked to send it, whoever issued its credential: the service, Keycloak, Entra.

    Tenancy(memberships=..., active_tenants=KeyValueActiveTenants())     per session, on the store
    Tenancy(memberships=..., active_tenants=LastCompany(database))       a table of the project's

    class LastCompany(ActiveTenants):
        def find(self, subject: str, session: str | None) -> str | None: ...
        def save(self, subject: str, session: str | None, tenant: str) -> None: ...

Context: what is remembered is a choice, never a right: it is judged against the memberships at
every call, as what a caller names is.
"""

from abc import ABC, abstractmethod


class ActiveTenants(ABC):
    """The port: the tenant each person, or each of their sessions, works in."""

    @abstractmethod
    def find(self, subject: str, session: str | None) -> str | None:
        """The tenant chosen last — `None` when none was: the credential's own then."""

    @abstractmethod
    def save(self, subject: str, session: str | None, tenant: str) -> None:
        """`tenant` chosen, from the next call on."""
