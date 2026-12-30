"""Roles and groups the Odoo 20 way: a catalog declared in code, who holds which as data, roles
defined at runtime, and what a caller holds resolved on every call — `Grants`, one object.

    from sincpro_framework.plugins.auth.grants import GrantCatalog, Grants, Role

    catalog = GrantCatalog([manager, portal], entitlements=[Entitlement("e-invoicing", ...)])
    grants = Grants(catalog, publisher=audit)                  # the context's store
    JwtProvider(..., resolvers=[grants])
    grants.assign("user:ana", "billing.manager", tenant="bo")
    grants.define("cash.desk", tenant="bo", implies={"billing.clerk"})

| Piece | Odoo 20 |
|---|---|
| `Category`, `Privilege`, `Role`, `GrantCatalog` | `ir.module.category`, `res.groups.privilege`, `res.groups` |
| `Grants` — `assign`, `unassign`, `set_level`, `entitle`, `withdraw` | the users screen |
| `Grants` — `define`, `remove`, `catalog`, `defined`, `problems` | groups created from the UI |
| `Grants.resolve`, `GrantResolver` (`RoleMapping`, `ScopeLimit`) | `all_group_ids`, resolved per call |
| `Assignment`, `SubjectGrants`, `GrantStore` (`KeyValueGrants`, `InMemoryGrants`; `DatabaseGrants` in `data_layer.orm`) | `group_ids` — what was assigned, never the closure |
| `RoleDefinition`, `RoleDefinitions` (`KeyValueRoleDefinitions`, `InMemoryRoleDefinitions`) | a `res.groups` row |
| `GrantChange`, `GrantAction` — what `Grants.allow` rules check | record rules on `res.users` |
| `Entitlement` | what a tenant bought |

`GrantResolver` alone resolves roles another system records (`GrantSource`), with nothing to
administer. `RolePermissions` is the short form: a table of roles to permissions, no catalog.
"""

from sincpro_framework.plugins.auth.grants.adapters.definitions import (
    InMemoryRoleDefinitions,
    KeyValueRoleDefinitions,
)
from sincpro_framework.plugins.auth.grants.adapters.stores import (
    InMemoryGrants,
    KeyValueGrants,
)
from sincpro_framework.plugins.auth.grants.domain.assignments import (
    Assignment,
    GrantSource,
    GrantStore,
    SubjectGrants,
)
from sincpro_framework.plugins.auth.grants.domain.catalog import (
    CatalogDescription,
    Category,
    Entitlement,
    GrantCatalog,
    Privilege,
    Role,
)
from sincpro_framework.plugins.auth.grants.domain.change_rules import GrantAction, GrantChange
from sincpro_framework.plugins.auth.grants.domain.definitions import (
    RoleDefinition,
    RoleDefinitions,
)
from sincpro_framework.plugins.auth.grants.domain.events import (
    EntitlementWithdrawn,
    LevelChanged,
    RoleAssigned,
    RoleChanged,
    RoleDefined,
    RoleRemoved,
    RoleUnassigned,
    TenantEntitled,
)
from sincpro_framework.plugins.auth.grants.domain.role_permissions import RolePermissions
from sincpro_framework.plugins.auth.grants.entrypoint.grants import Grants
from sincpro_framework.plugins.auth.grants.services.grant_resolver import (
    GrantResolver,
    RoleMapping,
    ScopeLimit,
)

__all__ = [
    "Assignment",
    "CatalogDescription",
    "Category",
    "Entitlement",
    "EntitlementWithdrawn",
    "GrantAction",
    "GrantCatalog",
    "GrantChange",
    "GrantResolver",
    "GrantSource",
    "GrantStore",
    "Grants",
    "InMemoryGrants",
    "InMemoryRoleDefinitions",
    "KeyValueGrants",
    "KeyValueRoleDefinitions",
    "LevelChanged",
    "Privilege",
    "Role",
    "RoleAssigned",
    "RoleChanged",
    "RoleDefined",
    "RoleDefinition",
    "RoleDefinitions",
    "RoleMapping",
    "RolePermissions",
    "RoleRemoved",
    "RoleUnassigned",
    "ScopeLimit",
    "SubjectGrants",
    "TenantEntitled",
]
