"""The identifiers tenancy ships — each reads what arrived with the call (`security.credentials`:
headers, host, metadata of any transport) or the deployment, and answers a tenant or nothing.

    Tenancy(identifiers=[ByHeader(), BySubdomain("app.sincpro.com"), ByDeployment()])
"""

import re

from sincpro_framework.observability.domain import deployment_tenant
from sincpro_framework.plugins.auth import security
from sincpro_framework.plugins.tenancy.domain import exceptions
from sincpro_framework.plugins.tenancy.domain.identification import TenantIdentifier


def _header(name: str) -> str | None:
    """A header of the call in progress — HTTP, gRPC metadata or a message's — or `None`."""
    arrived = security.credentials
    return None if arrived is None else arrived.headers.get(name.lower()) or None


class ByHeader(TenantIdentifier):
    """The tenant a header names: `X-Tenant-Id: acme` — a mobile app, a script, a partner."""

    def __init__(self, name: str = "x-tenant-id") -> None:
        self.name = name

    def identify(self) -> str | None:
        found = _header(self.name)
        return found.strip() if found else None


class ByHost(TenantIdentifier):
    """The tenant a host names, by a pattern with a `tenant` group:
    `ByHost(r"(?P<tenant>[a-z0-9-]+)\\.sincpro\\.app")` — a domain per customer. Hosts are
    matched whatever their case; a pattern with no `tenant` group is refused when built. A host
    the catalog does not hold (`www`, `api`) names no tenant."""

    ignores_unknown = True

    def __init__(self, pattern: str) -> None:
        self.pattern: re.Pattern[str] = re.compile(pattern, re.IGNORECASE)
        if "tenant" not in self.pattern.groupindex:
            raise exceptions.ProgrammingError(
                "ByHost needs a group named tenant in its pattern, as "
                f"(?P<tenant>[a-z0-9-]+)\\.example\\.com — not {pattern!r}"
            )

    def identify(self) -> str | None:
        host = (_header("host") or "").split(":", 1)[0].lower()
        found = self.pattern.fullmatch(host)
        return found.group("tenant") if found else None


class BySubdomain(ByHost):
    """The first label under `domain`: `acme.app.sincpro.com` under `app.sincpro.com` is `acme`."""

    def __init__(self, domain: str) -> None:
        super().__init__(rf"(?P<tenant>[^.]+)\.{re.escape(domain.lower())}")


class ByDeployment(TenantIdentifier):
    """The tenant the deployment serves — one deployment per customer (`TENANT`, or `tenant` in
    `OTEL_RESOURCE_ATTRIBUTES`), or the one given."""

    asserted_by_caller = False

    def __init__(self, tenant: str | None = None) -> None:
        self.tenant = tenant

    def identify(self) -> str | None:
        return self.tenant or deployment_tenant() or None
