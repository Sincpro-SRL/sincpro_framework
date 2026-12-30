"""Where the access policies are stored: in memory, or on a `KeyValueStore` — the
running context's when none is given (Redis), or `DatabaseKeyValue` on the project's database —
one versioned document per scope, written by compare-and-swap."""

from sincpro_framework.data_layer.store import KeyValueStore
from sincpro_framework.plugins.auth.access_control.domain.access_policies import (
    AccessPolicies,
    AccessPolicyStore,
)
from sincpro_framework.plugins.auth.administration.adapters.versioned_stores import (
    InMemoryVersionedStore,
    KeyValueVersionedStore,
)


class InMemoryAccessPolicies(InMemoryVersionedStore[AccessPolicies], AccessPolicyStore):
    """The requirements of this process — a test, a single replica."""

    def __init__(self) -> None:
        super().__init__(AccessPolicies)


class KeyValueAccessPolicies(KeyValueVersionedStore[AccessPolicies], AccessPolicyStore):
    """The requirements every replica shares — `<key>` for every tenant, `<key>:<tenant>`."""

    def __init__(
        self, store: KeyValueStore | None = None, key: str = "sincpro:auth:requirements"
    ) -> None:
        """`store` — the running context's when not given."""
        super().__init__(AccessPolicies, key, store)
