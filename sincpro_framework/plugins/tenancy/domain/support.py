"""A support access: someone of the platform let into a customer's tenant for a reason, until a
moment — what a support agent opens before helping a company with its own data, and what an
audit reads afterwards.

    SupportAccess(subject="user:soporte-1", tenant="acme",
                  reason="ticket #4127: the invoice will not print", until=<in 30 minutes>)

Context: the caller is no member of the tenant; the access is what lets it in, only until it
ends, and every execution in that tenant is recorded with its reason (`TenantEnteredAcross`).
Who may open one is auth's to decide — the use case that opens it is guarded like any other.
"""

from datetime import datetime

from sincpro_framework.sincpro_abstractions import ImmutableDataTransferObject


class SupportAccess(ImmutableDataTransferObject):
    """`subject` let into `tenant` for `reason` until `until`."""

    subject: str
    tenant: str
    reason: str
    until: datetime
