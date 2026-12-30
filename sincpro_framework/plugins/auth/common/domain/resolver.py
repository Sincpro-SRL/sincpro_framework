"""`IdentityResolver`: what turns the identity a credential proved into the identity the service
acts with — its roles mapped, its permissions resolved from a store, narrowed by its scopes and
its tenant's plan. ASP.NET calls it a claims transformation.

    class TenantAgents:
        def resolve(self, identity: Identity) -> Identity:
            agents = registry.agents_of(acting_tenant(identity))
            return identity.model_copy(update={"permissions": identity.permissions | agents})

    JwtProvider(issuers=[keycloak], resolvers=[GrantResolver(catalog, store), TenantAgents()])

Context: a resolver runs when a provider authenticates, and again when the call chooses another
tenant (`acting_tenant(identity)`: the identity's own, else the one its call names) — so `has_permission` answers from
the identity, and a catalog of fifty use cases asks nothing more. It belongs to a provider, never
to `AccessControl`: a service token or an API key arrives with its permissions already resolved,
and a resolver applied to every identity would grant twice or narrow wrongly. `RolePermissions`
is one, unchanged.
"""

from collections.abc import Iterable
from typing import Protocol

from sincpro_framework.plugins.auth.common.domain.identity import Identity


class IdentityResolver(Protocol):
    """The port: the identity, resolved further — never `None`; a resolver that has nothing to
    add answers it as it came."""

    def resolve(self, identity: Identity) -> Identity:
        """`identity` with what this resolver knows of it — roles, permissions, a tenant."""
        ...


class _Resolution:
    """What an identity was resolved from: what came in, the resolvers, the tenant they answered
    for, and what they answered. Equal to any other: how an identity was reached is no part of
    who it is."""

    __slots__ = ("answered", "came_as", "resolvers", "tenant")

    def __init__(
        self,
        came_as: Identity,
        resolvers: tuple[IdentityResolver, ...],
        tenant: str | None,
        answered: Identity,
    ) -> None:
        self.came_as = came_as
        self.resolvers = resolvers
        self.tenant = tenant
        self.answered = (answered.roles, answered.permissions, answered.scopes)

    def answers(self, identity: Identity) -> bool:
        """Whether `identity` still holds what the resolvers answered — one narrowed since is
        never resolved back to what it was."""
        return self.answered == (identity.roles, identity.permissions, identity.scopes)

    def __eq__(self, other: object) -> bool:
        return other is None or isinstance(other, _Resolution)

    __hash__ = None  # type: ignore[assignment]


def resolved(
    identity: Identity, resolvers: Iterable[IdentityResolver], tenant: str | None = None
) -> Identity:
    """`identity` through each resolver, in order — each sees what the previous one answered. The
    answer remembers what it came from, for `resolved_in`; `tenant` is the one the call acts in
    when the identity has none of its own."""
    chain = tuple(resolvers)
    if not chain:
        return identity
    found = identity
    for resolver in chain:
        found = resolver.resolve(found)
    found = found.model_copy()
    # A private attribute is given to an immutable model, which a type checker takes as a field.
    setattr(found, "_resolution", _Resolution(identity, chain, found.tenant or tenant, found))
    return found


def resolved_in(identity: Identity, tenant: str) -> Identity:
    """`identity` with what it holds in `tenant`, the one its call chose: its resolvers asked
    again from what its credential proved.

        ana = resolved(Identity.user("user:ana"), [GrantResolver(catalog, grants)])
        resolved_in(ana, "globex").permissions    ->  what ana was granted in globex
        resolved_in(of_acme, "globex").tenant     ->  "globex", acme's roles left in acme

    Context: a credential is verified before the tenant of its call is known — a member of
    several companies names one per call —, and a role is held in a tenant. An identity of no
    tenant stays of none: it acts in `tenant` through the context, as a platform's does.

    1. Never resolved, or narrowed since: as it is — in `tenant`, without what it holds in its
       own, when that is another (`Identity.in_tenant`).
    2. Resolved for `tenant` already: as it is.
    3. What came in, itself resolved in `tenant` — a provider that resolves what another one
       answered —, through the resolvers again.
    Final: in `tenant` whatever a resolver insists on.
    """
    resolution = identity._resolution
    if resolution is None or not resolution.answers(identity):
        return identity if identity.tenant is None else identity.in_tenant(tenant)
    if resolution.tenant == tenant:
        return identity
    found = resolved(resolved_in(resolution.came_as, tenant), resolution.resolvers, tenant)
    if found.tenant is not None:
        found = found.in_tenant(tenant)
    return found.model_copy(update={"provider": identity.provider})
