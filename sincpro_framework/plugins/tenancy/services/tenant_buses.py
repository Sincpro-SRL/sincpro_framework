"""Which `Tenancy` is on each bus of the process — and on each generation `fresh()` makes of it —,
with what a use case that declares nothing gets there.

    tenant_buses[billing]   ->  (the Tenancy `tenancy.on(billing)` put there, WhenUndeclared.ISOLATE)

Context: what a wire asks to publish what each use case decided (`x-sincpro-tenancy`). Weak: a bus
that goes away takes its entry with it.
"""

from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from sincpro_framework.plugins.tenancy.domain.discriminator import WhenUndeclared

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext

tenant_buses: "WeakKeyDictionary[BoundedContext, tuple[Any, WhenUndeclared]]" = (
    WeakKeyDictionary()
)
"""The `Tenancy` on each bus of the process, and what its undeclared use cases get, by the bus."""
