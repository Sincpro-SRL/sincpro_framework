"""`sincpro_framework.plugins.tenancy` — multi-tenancy, opt-in and decoupled.

    from sincpro_framework.plugins.tenancy import Tenancy

    tenancy = Tenancy()
    tenancy.discriminator(Invoice)          what is partitioned by tenant
    tenancy.on(billing)                     the tenant context resolved per call, `self.tenancy`

    @tenancy.isolated                       a use case that works inside its tenant

The pieces, each usable alone:

| Piece | What it is |
|---|---|
| `TenantContext` | the tenants an execution works in — active (`tenant_id`), selected (`tenant_ids`) |
| `TenantDiscriminator`, `Shared` | the field that partitions an aggregate; whether an empty one is everyone's — written by every tenant or read-only; whether a company's records are read in its branches; whether a stored record may change tenant |
| `TenantFilter`, `Discriminators` | tenancy as a data filter applied to an execution: reads narrowed, new records stamped, writes outside not found |
| `WhenMissing` | what an isolated use case does with no tenant: `RAISE`, `SKIP`, `SHARED` |
| `WhenUndeclared` | what a bus does with a use case that declares nothing: `ISOLATE`, `WARN`, `IGNORE` |
| `TenantIdentifier`, `ByHeader`, `ByHost`, `BySubdomain`, `ByDeployment` | where the tenant comes from when the context names none — a port and the shipped ways |
| `Memberships`, `Membership` | the tenants a subject may select — a port |
| `IdentityMemberships` | the tenants the verified token carries: a token of no tenant names none |
| `MembershipRoles` | auth's roles read from the memberships: a member's role in a tenant is its role there |
| `TenantCatalog`, `Tenant`, `TenantStatus` | the tenants a service knows: lifecycle, hierarchy, placement, settings — a port |
| `CachedMemberships`, `CachedTenantCatalog` | either port read through a `Cache` for a `ttl`: what changes through it is forgotten at once |
| `PerTenant` | a resource per tenant — its database, its Odoo, its client — for the silo and bridge models |
| `Tenancy` | the doors to each use case: a decorator for a use case, a `with` for a block, `self.tenancy` |
| `TenancyDescription` | what `tenancy.describe()` answers — each bus, use case and partitioned aggregate; `tenancy.find_problems()` beside it |
| `IsolatedRepository` | one repository whose every call runs isolated |
| `TenantOwnedMixin` | a recipe: an aggregate that declares `tenant_id` |
| `TenantUseCases` and its DTOs | the built-in use cases: the caller's tenant context, the catalog, the memberships |
| `TenantAdded`, `TenantStatusChanged`, `TenantEnteredAcross` | what tenancy tells `Tenancy(publisher=...)`: a tenant's lifecycle, support let in by `cross_tenant` or a support access |
| `SupportAccess`, `SupportAccesses` | someone of the platform let into a customer's tenant for a reason, until it ends — and where they are held; `SupportAccessOpened`, `SupportAccessClosed` told |
| `TenantSessions` | where a member who leaves a tenant is signed out of it, and its session is moved to another — auth's `TokenIssuer` |
| `ActiveTenants`, `KeyValueActiveTenants` | the tenant a person chose, remembered for sessions somebody else issues — a port and the shipped way |
| `IdentityTenant` | whether the tenant of a credential is the only one its calls work in, or where they start |

A project with a multi-tenancy of its own uses none of it: the execution context carries
`tenant_id` and `tenant_ids` all the same, and data filters take any rule.
"""

from sincpro_framework.plugins.tenancy.adapters.active_tenants import (
    InMemoryActiveTenants,
    KeyValueActiveTenants,
    RememberedBy,
)
from sincpro_framework.plugins.tenancy.adapters.cached import (
    CachedMemberships,
    CachedTenantCatalog,
)
from sincpro_framework.plugins.tenancy.adapters.grants import MembershipRoles
from sincpro_framework.plugins.tenancy.adapters.identification import (
    ByDeployment,
    ByHeader,
    ByHost,
    BySubdomain,
)
from sincpro_framework.plugins.tenancy.adapters.identity import IdentityMemberships
from sincpro_framework.plugins.tenancy.adapters.memory import (
    InMemoryMemberships,
    InMemoryTenantCatalog,
)
from sincpro_framework.plugins.tenancy.adapters.support import SupportAccesses
from sincpro_framework.plugins.tenancy.domain.active_tenants import ActiveTenants
from sincpro_framework.plugins.tenancy.domain.catalog import (
    Tenant,
    TenantCatalog,
    TenantStatus,
)
from sincpro_framework.plugins.tenancy.domain.description import TenancyDescription
from sincpro_framework.plugins.tenancy.domain.discriminator import (
    Shared,
    TenantDiscriminator,
    WhenMissing,
    WhenUndeclared,
)
from sincpro_framework.plugins.tenancy.domain.events import (
    SupportAccessClosed,
    SupportAccessOpened,
    TenancyEvent,
    TenantAdded,
    TenantEnteredAcross,
    TenantStatusChanged,
)
from sincpro_framework.plugins.tenancy.domain.exceptions import (
    TenantNotAllowed,
    TenantRequired,
)
from sincpro_framework.plugins.tenancy.domain.identification import TenantIdentifier
from sincpro_framework.plugins.tenancy.domain.identity_tenant import IdentityTenant
from sincpro_framework.plugins.tenancy.domain.memberships import Membership, Memberships
from sincpro_framework.plugins.tenancy.domain.sessions import TenantSessions
from sincpro_framework.plugins.tenancy.domain.support import SupportAccess
from sincpro_framework.plugins.tenancy.domain.tenant_context import TenantContext
from sincpro_framework.plugins.tenancy.domain.tenant_owned import TenantOwnedMixin
from sincpro_framework.plugins.tenancy.entrypoint.tenancy import Tenancy
from sincpro_framework.plugins.tenancy.entrypoint.use_cases import (
    CloseSupportAccess,
    GetTenantContext,
    JoinTenant,
    LeaveTenant,
    ListTenantMembers,
    ListTenants,
    OpenSupportAccess,
    PutTenant,
    ResponseMembership,
    ResponseSupportAccess,
    ResponseTenant,
    ResponseTenantContext,
    ResponseTenantMembers,
    ResponseTenants,
    ResponseTenantSwitched,
    SwitchTenant,
    TenantUseCases,
)
from sincpro_framework.plugins.tenancy.services.discrimination import (
    TENANT_FILTER,
    Discriminators,
    TenantFilter,
)
from sincpro_framework.plugins.tenancy.services.per_tenant import PerTenant
from sincpro_framework.plugins.tenancy.services.views import IsolatedRepository

__all__ = [
    "ActiveTenants",
    "IdentityTenant",
    "InMemoryActiveTenants",
    "KeyValueActiveTenants",
    "RememberedBy",
    "ByDeployment",
    "ByHeader",
    "ByHost",
    "BySubdomain",
    "CachedMemberships",
    "CachedTenantCatalog",
    "CloseSupportAccess",
    "PerTenant",
    "TenantIdentifier",
    "Discriminators",
    "GetTenantContext",
    "JoinTenant",
    "LeaveTenant",
    "ListTenantMembers",
    "ListTenants",
    "OpenSupportAccess",
    "PutTenant",
    "ResponseMembership",
    "ResponseSupportAccess",
    "ResponseTenant",
    "ResponseTenantContext",
    "ResponseTenantMembers",
    "ResponseTenants",
    "ResponseTenantSwitched",
    "SwitchTenant",
    "TenantUseCases",
    "IdentityMemberships",
    "InMemoryMemberships",
    "InMemoryTenantCatalog",
    "IsolatedRepository",
    "Membership",
    "MembershipRoles",
    "Memberships",
    "Shared",
    "SupportAccess",
    "SupportAccessClosed",
    "SupportAccessOpened",
    "SupportAccesses",
    "TENANT_FILTER",
    "Tenancy",
    "TenancyDescription",
    "Tenant",
    "TenantAdded",
    "TenantCatalog",
    "TenantContext",
    "TenantDiscriminator",
    "TenantEnteredAcross",
    "TenantFilter",
    "TenantNotAllowed",
    "TenantOwnedMixin",
    "TenantRequired",
    "TenantSessions",
    "TenancyEvent",
    "TenantStatus",
    "TenantStatusChanged",
    "WhenMissing",
    "WhenUndeclared",
]
