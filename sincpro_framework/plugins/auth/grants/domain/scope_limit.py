"""What a client may do for a person: never more than the scopes of its token say."""

from collections.abc import Iterable, Mapping
from fnmatch import fnmatchcase

from sincpro_framework.plugins.auth.common.domain.identity import Identity


class ScopeLimit:
    """What a token's scopes allow, as permission patterns — a client acting for a person never
    does more than its scopes say, whatever the person may.

        ScopeLimit({"billing:read": ["billing.*.read"], "billing:write": ["billing.*"]},
                     first_party={"billing-web"})

    Context: a first-party client — the service's own application — acts with everything its
    person holds: its token carries `openid profile`, never the service's scopes.
    """

    def __init__(
        self, scopes: Mapping[str, Iterable[str]], first_party: Iterable[str] = ()
    ) -> None:
        self.scopes: dict[str, tuple[str, ...]] = {
            scope: tuple(patterns) for scope, patterns in scopes.items()
        }
        self.first_party: frozenset[str] = frozenset(first_party)

    def restrict(self, permissions: frozenset[str], identity: Identity) -> frozenset[str]:
        """`permissions` a pattern of the identity's scopes allows — all of them for a
        first-party client."""
        if identity.client is not None and identity.client in self.first_party:
            return permissions
        patterns = [one for scope in identity.scopes for one in self.scopes.get(scope, ())]
        return frozenset(
            permission
            for permission in permissions
            if any(fnmatchcase(permission, pattern) for pattern in patterns)
        )
