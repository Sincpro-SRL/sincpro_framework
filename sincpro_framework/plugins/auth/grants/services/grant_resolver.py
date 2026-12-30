"""`GrantResolver`: the identity a credential proved, with the permissions it holds here — the
roles its token carries mapped to the catalog's, the roles assigned in the store, their closure,
what they grant, gated by what the tenant bought and narrowed by the token's scopes.

    resolver = GrantResolver(
        catalog,
        grants,                                        a GrantStore — the roles given here
        role_mapping=RoleMapping({"app:billing": "billing.clerk"}),
        scope_limit=ScopeLimit({"billing:read": ["billing.*.read"]}, first_party={"billing-web"}),
        entitlements=True,
        revocations=revocations,
    )
    JwtProvider(keycloak, resolvers=[resolver])

Context: what a subject holds is cached per subject, tenant and permission version: an
assignment bumps the subject's version (`Grants`), an entitlement the tenant's, so
the next call on any replica resolves anew — no wait for a token to expire. Permissions land in
`Identity.permissions`, and `has_permission` stays a set lookup.
"""

from collections.abc import Iterable, Mapping
from datetime import timedelta
from fnmatch import fnmatchcase

from sincpro_framework.data_layer.caching import Cache, CachePolicy, JsonCodec, TimeToLive
from sincpro_framework.plugins.auth.common.domain.identity import Identity
from sincpro_framework.plugins.auth.common.domain.revocations import (
    Revocations,
    tenant_subject,
)
from sincpro_framework.plugins.auth.common.infrastructure.security_context import (
    acting_tenant,
)
from sincpro_framework.plugins.auth.grants.domain.assignments import (
    GrantSource,
    SubjectGrants,
)
from sincpro_framework.plugins.auth.grants.domain.catalog import CatalogSource


class RoleMapping:
    """The roles a token carries, named as the catalog names them.

    RoleMapping({"app:billing": "billing.clerk", "sincpro:finance": ["billing.manager"]})
        .map_roles({"app:billing", "offline_access"})   ->  {"billing.clerk"}
    """

    def __init__(
        self, mapping: Mapping[str, str | Iterable[str]], include_unmapped: bool = False
    ) -> None:
        """`include_unmapped` includes a role the mapping does not name, as it came."""
        self.mapping: dict[str, frozenset[str]] = {
            key: frozenset({value}) if isinstance(value, str) else frozenset(value)
            for key, value in mapping.items()
        }
        self.include_unmapped = include_unmapped

    def map_roles(self, roles: Iterable[str]) -> frozenset[str]:
        """The catalog's roles for `roles`."""
        found: set[str] = set()
        for role in roles:
            if role in self.mapping:
                found |= self.mapping[role]
            elif self.include_unmapped:
                found.add(role)
        return frozenset(found)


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


class GrantResolver:
    """An `IdentityResolver` over a catalog — a `GrantCatalog`, or `TenantCatalogs` with the
    roles defined at runtime — and, given one, a `GrantSource`."""

    def __init__(
        self,
        catalog: CatalogSource,
        source: GrantSource | None = None,
        role_mapping: RoleMapping | None = None,
        scope_limit: ScopeLimit | None = None,
        entitlements: bool = False,
        revocations: Revocations | None = None,
        cache: Cache | None = None,
        cache_ttl: timedelta = timedelta(minutes=5),
    ) -> None:
        """`entitlements` filters permissions by the tenant's — recorded by `source`;
        `revocations` keys the cache by the permission versions it stores."""
        self.catalog = catalog
        self.source = source
        self.role_mapping = role_mapping
        self.scope_limit = scope_limit
        self.entitlements = entitlements
        self.revocations = revocations
        self.cache: Cache = cache or Cache(namespace="auth-grants")
        self._policy: CachePolicy[SubjectGrants] = CachePolicy(
            freshness=TimeToLive(ttl=cache_ttl)
        )
        self._codec = JsonCodec(SubjectGrants)

    def _versions(self, identity: Identity) -> tuple[int, int]:
        """The subject's and the tenant's permission versions — 0 without revocations; the ones
        the provider already read in this authentication, never read twice."""
        if self.revocations is None:
            return 0, 0
        acting = acting_tenant(identity)
        if not (self.entitlements and acting):
            return self.revocations.permission_version(identity.subject), 0
        tenant = tenant_subject(acting)
        versions = self.revocations.permission_versions(identity.subject, tenant)
        return versions[identity.subject], versions[tenant]

    def load_grants(self, identity: Identity, tenant: str | None = None) -> SubjectGrants:
        """What the source says `identity` holds in `tenant` — the one it acts in when not
        given — cached per subject, tenant and versions."""
        source = self.source
        if source is None:
            return SubjectGrants()
        if tenant is None:
            tenant = acting_tenant(identity)
        key = ("held", identity.subject, tenant, *self._versions(identity))
        return self.cache.get_or_compute(
            key,
            lambda: source.grants_of(identity.subject, tenant),
            self._policy,
            self._codec,
        )

    def _platform_grants(
        self, identity: Identity, tenant: str | None
    ) -> tuple[frozenset[str], frozenset[str]]:
        """Context: an identity of no tenant acting in one keeps what it was assigned in no
        tenant — a platform's support role holds in every tenant it enters.

        Final: those roles' closure and what they grant, beside the tenant's — never filtered by
        the tenant's entitlements, which entitle the tenant, not the platform.
        """
        if identity.tenant is not None or tenant is None or self.source is None:
            return frozenset(), frozenset()
        source = self.source
        key = ("held", identity.subject, None, *self._versions(identity))
        held = self.cache.get_or_compute(
            key, lambda: source.grants_of(identity.subject, None), self._policy, self._codec
        )
        effective = self.catalog.cached(None)
        catalog = effective.catalog
        roles = catalog.closure(
            frozenset(
                one
                for one in held.roles
                if one in catalog.roles and one not in effective.retired
            )
        )
        return roles, catalog.permissions_of(roles)

    def resolve(self, identity: Identity) -> Identity:
        """`identity` with the roles it holds — their closure — and what they grant.

        1. The token's roles, mapped to the catalog's (as they came without a mapping).
        2. The roles the source assigns that the tenant's catalog declares, unioned — an
           assignment of a role removed, or retired, grants nothing, nor passes `auth.role(...)`.
        3. Their closure, and what it grants — beside what the token itself carried.
        4. Filtered by the tenant's entitlements, when asked and the source records them — a
           platform identity, acting in no tenant, is entitled by no tenant and keeps them.
        4.1 An identity of no tenant acting in one keeps the roles it holds in no tenant
            (`_platform_grants`).
        5. Restricted by the scope limit, when there is one.
        Final: when 4 or 5 took a permission away, only the roles whose every grant is left —
        `auth.role(...)` never admits a client, or a tenant, the permissions refuse: a reports
        app scoped to `billing:read` acts as a clerk, never as the manager its person is.
        """
        from_token = (
            self.role_mapping.map_roles(identity.roles)
            if self.role_mapping
            else identity.roles
        )
        held = self.load_grants(identity)
        tenant = acting_tenant(identity)
        effective = self.catalog.cached(tenant)
        catalog = effective.catalog
        assigned = frozenset(
            one for one in held.roles if one in catalog.roles and one not in effective.retired
        )
        roles = catalog.closure(from_token | assigned)
        granted = identity.permissions | catalog.permissions_of(roles)
        permissions = granted
        if self.entitlements and held.entitlements is not None and tenant is not None:
            permissions = catalog.filter_by_entitlements(permissions, held.entitlements)
        platform_roles, platform_permissions = self._platform_grants(identity, tenant)
        roles, permissions = roles | platform_roles, permissions | platform_permissions
        granted = granted | platform_permissions
        if self.scope_limit is not None:
            permissions = self.scope_limit.restrict(permissions, identity)
        if permissions != granted:
            roles = frozenset(
                one for one in roles if catalog.permissions_of({one}) <= permissions
            )
        return identity.model_copy(update={"roles": roles, "permissions": permissions})
