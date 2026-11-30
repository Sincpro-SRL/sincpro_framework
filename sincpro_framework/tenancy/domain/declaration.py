"""What a use case declares about tenants — written on its class by the decorators of `Tenancy`,
read by the interceptor `tenancy.on(bus)` puts on the bus.

    @tenancy.isolated                             ->  TenantDeclaration(isolated=WhenMissing.RAISE)
    @tenancy.without_tenant(reason="a report")    ->  TenantDeclaration(across="a report")
    @tenancy.each_tenant(concurrency=8)           ->  TenantDeclaration(each=8)

Context: a declaration is held on the class, so a subclass inherits its parent's and adds its own
over it.
"""

from dataclasses import dataclass, replace
from typing import Any

from sincpro_framework.tenancy.domain import exceptions
from sincpro_framework.tenancy.domain.catalog import TenantStatus
from sincpro_framework.tenancy.domain.discriminator import WhenMissing

DECLARED = "__sincpro_tenancy__"
"""The attribute of a use case's class its declaration is held in."""


@dataclass(frozen=True)
class TenantDeclaration:
    """What a use case declared about tenants."""

    isolated: WhenMissing | None = None
    required: bool = False
    across: str | None = None
    """The reason it works across tenants, when it does."""
    each: int | None = None
    """How many tenants at once, when it runs once per tenant."""
    status: TenantStatus = TenantStatus.ACTIVE
    """The tenants it runs once for, when it does — setting new ones up, taking old ones down."""

    @staticmethod
    def of(handler: Any) -> "TenantDeclaration | None":
        """What `handler` declared — its own, or its parent's; `None` when nothing."""
        return getattr(handler, DECLARED, None)

    @staticmethod
    def add[H](handler: H, **declared: Any) -> H:
        """Adds to what `handler` declared — its own declaration, over what it inherits. Only a
        class is declared: an option given in the handler's place is refused with how to name it.
        """
        if not isinstance(handler, type):
            raise exceptions.ProgrammingError(
                f"a tenancy declaration decorates a use case class, not {handler!r} — options "
                "go by name: @tenancy.each_tenant(concurrency=8), "
                "@tenancy.isolated(when_missing=WhenMissing.SKIP)"
            )
        current = TenantDeclaration.of(handler) or TenantDeclaration()
        setattr(handler, DECLARED, replace(current, **declared))
        return handler
