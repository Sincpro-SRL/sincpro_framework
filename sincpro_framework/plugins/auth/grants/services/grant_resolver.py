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

from datetime import timedelta

from sincpro_framework.data_layer.caching import CachePolicy, TimeToLive
from sincpro_framework.data_layer.caching.adapters.json_codec import JsonCodec
from sincpro_framework.data_layer.caching.services.cache import Cache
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
from sincpro_framework.plugins.auth.grants.domain.role_mapping import RoleMapping
from sincpro_framework.plugins.auth.grants.domain.scope_limit import ScopeLimit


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
