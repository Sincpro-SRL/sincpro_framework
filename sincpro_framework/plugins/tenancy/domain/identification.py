"""Tenant identification — where a tenant comes from when the execution context names none: a
header, a subdomain, the deployment (stancl's *identification*, ABP's *tenant resolvers*).

    class ByApiKey(TenantIdentifier):
        def identify(self) -> str | None:
            key = security.credentials.headers.get("x-api-key") if security.credentials else None
            return keys.tenant_of(key) if key else None

Context: an identifier answers a tenant or nothing, and says whether the caller asserted it —
a header or a host is the caller's word and is validated against its memberships; the
deployment's tenant is configuration and is not.
"""

from abc import ABC, abstractmethod


class TenantIdentifier(ABC):
    """One way to find the tenant of a call. `identify` is the whole contract."""

    asserted_by_caller: bool = True
    """Whether what it answers is the caller's word — validated against its memberships."""
    ignores_unknown: bool = False
    """Whether an answer the catalog does not hold names no tenant — a host such as `www` — and
    the next identifier is asked; otherwise it is a tenant that does not exist, refused."""

    @abstractmethod
    def identify(self) -> str | None:
        """The tenant of the call in progress, or `None` when this way does not say one."""
