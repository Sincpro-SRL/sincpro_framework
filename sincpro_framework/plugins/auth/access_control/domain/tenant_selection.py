"""`TenantSelection`: which tenant the caller of a use case acts in, when something on its bus
decides it — the port the guard asks before it decides anything, so a permission is judged in the
tenant the call chose.

    class ByCompanyHeader:
        def select(self, command, identity, context):
            return security.credentials.headers.get("x-company")      judged by the project

    select_tenants(billing, ByCompanyHeader())

Context: auth knows who calls; which tenants they may work in, and where they said which, is
tenancy's. `Tenancy.on(billing)` answers this port by itself; a project with a tenancy of its own
answers it, or leaves it: with none, an identity of a tenant acts in that one alone, and one of no
tenant where its call says.
"""

from typing import TYPE_CHECKING, Any, Protocol
from weakref import WeakKeyDictionary

from sincpro_framework.plugins.auth.common.domain.identity import Identity

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext


class TenantSelection(Protocol):
    """The port: the tenant a call acts in."""

    def select(self, command: type, identity: Identity, context: Any) -> str | None:
        """The tenant `identity` acts in when it runs `command` — written by the selection on
        `context` too, where the use case reads it. `None` leaves the identity as it is: no
        tenant, or one the code chose. Raising refuses the call."""
        ...


tenant_selections: "WeakKeyDictionary[BoundedContext, TenantSelection]" = WeakKeyDictionary()
"""What selects the tenant on each bus of the process — weak: a bus that goes away takes its entry
with it."""


def select_tenants(bounded_context: "BoundedContext", selection: TenantSelection) -> None:
    """`selection` decides the tenant of every call the guard of `bounded_context` lets in."""
    tenant_selections[bounded_context] = selection
