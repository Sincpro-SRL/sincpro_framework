"""A support access opened or closed — the use case behind `tenancy.open_support_access(...)` and
the built-in `OpenSupportAccess`: someone of the platform let into a customer's tenant for a
reason, until a moment.

    opened(resolution, "acme", "ticket #4127: the invoice will not print", timedelta(minutes=30))
        ->  SupportAccess(subject="user:soporte-1", tenant="acme", reason=…, until=…),
            SupportAccessOpened told
    closed(resolution, "acme")    ->  None, SupportAccessClosed told

Context: the caller in play is who is let in — a known caller, with a reason; the tenant must be
one the catalog serves. Who may open one is auth's: the use case that calls this is guarded.
"""

from datetime import timedelta

from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.plugins.tenancy.adapters.support import SupportAccesses
from sincpro_framework.plugins.tenancy.domain import exceptions
from sincpro_framework.plugins.tenancy.domain.events import (
    SupportAccessClosed,
    SupportAccessOpened,
)
from sincpro_framework.plugins.tenancy.domain.support import SupportAccess
from sincpro_framework.plugins.tenancy.services import publication
from sincpro_framework.plugins.tenancy.services.resolution import Resolution


def _support_and_subject(resolution: Resolution) -> tuple[SupportAccesses, str]:
    """The support accesses — `ProgrammingError` without them — and the caller in play —
    `TenantNotAllowed` for a caller nobody knows."""
    if resolution.support is None:
        raise exceptions.ProgrammingError(
            "support accesses are stored somewhere — Tenancy(support=SupportAccesses(...))"
        )
    subject = use_context().get(ContextKey.USER_ID)
    if not subject:
        raise exceptions.TenantNotAllowed("a support access is opened by a known caller")
    return resolution.support, subject


def opened(
    resolution: Resolution, tenant: str, reason: str, lasting: timedelta
) -> SupportAccess:
    """The caller let into `tenant` for `reason` until `lasting` from now.

    1. The support accesses and the caller in play.
    2. A reason, and a time it lasts — at most what the support accesses allow (`longest`) —:
       `InvalidValue` otherwise.
    3. A tenant the catalog serves — `TenantNotAllowed` otherwise.
    Final: the access held until it ends, `SupportAccessOpened` told.
    """
    support, subject = _support_and_subject(resolution)
    if not reason.strip():
        raise exceptions.InvalidValue(
            "a support access says why it is opened", field="reason"
        )
    if lasting <= timedelta(0):
        raise exceptions.InvalidValue("a support access lasts some time", field="lasting")
    if lasting > support.longest:
        raise exceptions.InvalidValue(
            f"a support access lasts at most {support.longest}", field="lasting"
        )
    found = None if resolution.catalog is None else resolution.catalog.get(tenant)
    if resolution.catalog is not None and (found is None or not found.is_active):
        state = "unknown" if found is None else found.status.value
        raise exceptions.TenantNotAllowed(f"the tenant {tenant!r} is {state}")
    access = SupportAccess(
        subject=subject, tenant=tenant, reason=reason.strip(), until=support.now() + lasting
    )
    support.open(access)
    publication.publish(
        resolution.publisher,
        SupportAccessOpened(entity_id=tenant, reason=access.reason, until=access.until),
    )
    return access


def closed(resolution: Resolution, tenant: str) -> None:
    """The caller's support access to `tenant` ended now, `SupportAccessClosed` told."""
    support, subject = _support_and_subject(resolution)
    support.close(subject, tenant)
    publication.publish(resolution.publisher, SupportAccessClosed(entity_id=tenant))
