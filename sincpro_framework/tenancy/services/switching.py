"""Switching tenant — the use case of working in other tenants for a block: one (ABP's
`CurrentTenant.Change`, acts_as_tenant's `with_tenant`) or a sub-selection, validated against the
caller as an entrance is.

    with working_in(resolution, ["acme"], "acme"):
        billing(CommandIssueInvoice(...))
"""

from collections.abc import Generator, Iterable
from contextlib import contextmanager

from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.tenancy.domain.catalog import TenantStatus
from sincpro_framework.tenancy.domain.tenant_context import TenantContext
from sincpro_framework.tenancy.services.resolution import Resolution


@contextmanager
def working_in(
    resolution: Resolution,
    tenants: Iterable[str],
    active: str | None = None,
    branches: bool = False,
    status: TenantStatus = TenantStatus.ACTIVE,
) -> Generator[TenantContext]:
    """The block works in `tenants`, writing to `active` — the only one when one is named —, and
    in the active branches under them when `branches` asks; a tenant in `status` is worked in as
    an active one is — the code setting it up or taking it down."""
    named = list(dict.fromkeys(tenants))
    if active is None and len(named) == 1:
        active = named[0]
    selected = list(resolution.branches_of(named)) if branches else named
    values = {ContextKey.TENANT_IDS: selected, ContextKey.TENANT_ID: active}
    with use_context().scoped(values) as scope:
        yield resolution.resolved(scope, status)
