# Grants, roles and permissions

Permissions identify actions the service can authorize. Grants connect effective permissions to roles and assignments. A use case should declare the permission needed for its operation and keep business-state checks in the application.

Review effective permissions at tenant and actor boundaries, including any expansion through roles. Test the denied case independent of whether an entrypoint can discover the operation.

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### The catalog

```python
from sincpro_framework.plugins.auth import Permission
from sincpro_framework.plugins.auth.grants import Category, Entitlement, GrantCatalog, Privilege, Role


class BillingPermission(Permission):
    READ = "billing.invoice.read"
    ISSUE = "billing.invoice.issue"
    APPROVE = "billing.payment.approve"
    PORTAL = "portal.invoice.read"


accounting = Category("accounting", "Accounting")
invoicing = Privilege("invoicing", "Invoicing", category=accounting, placeholder="No access")
clerk = Role("billing.clerk", "Clerk", grants={BillingPermission.READ}, privilege=invoicing, sequence=10)
manager = Role("billing.manager", "Manager", grants={BillingPermission.ISSUE}, implies=(clerk,),
               privilege=invoicing, sequence=20)
approver = Role("billing.approver", "Approver", grants={BillingPermission.APPROVE}, implies=(manager,))
portal = Role("portal", "Portal", grants={BillingPermission.PORTAL}, disjoint={"billing.clerk"})

catalog = GrantCatalog(
    [approver, portal],
    entitlements=[Entitlement("e-invoicing", gates={BillingPermission.ISSUE})],
)

assert catalog.permissions_of({"billing.approver"}) == {
    BillingPermission.READ, BillingPermission.ISSUE, BillingPermission.APPROVE}
assert catalog.conflicts({"portal", "billing.manager"}) == [
    "billing.clerk and portal are never held together"]
assert catalog.level_of("invoicing", {"billing.approver"}) == manager
```

### Who holds which — `Grants`

```python
from datetime import UTC, datetime, timedelta

from sincpro_framework.plugins.auth import Identity, InvalidGrant, PermissionDenied, security
from sincpro_framework.plugins.auth.grants import Grants
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue

store = InMemoryKeyValue()                        # the context's store when not given: Redis
grants = Grants(catalog, store=store)

with security.as_system("the platform opens tenant bo"):
    grants.set_level("user:ana", "invoicing", "billing.manager", tenant="bo")   # one level
    grants.assign("user:ana", "billing.approver", tenant="bo",
                  until=datetime.now(UTC) + timedelta(days=1))
    grants.entitle("bo", "e-invoicing")
    try:
        grants.assign("user:ana", "portal", tenant="bo")
    except InvalidGrant as refused:
        assert "never held together" in str(refused)

assert {one.role for one in grants.assignments_of("user:ana", "bo")} == {
    "billing.manager", "billing.approver"}

bo_admin = Identity.user(
    "user:root-bo", tenant="bo", roles={"billing.clerk"}, permissions={BillingPermission.READ},
)                                                   # bo's administrator: a clerk
with security.as_identity(bo_admin):
    grants.assign("user:bea", "billing.clerk", tenant="bo")       # it holds the role it gives
    try:
        grants.assign("user:bea", "billing.manager", tenant="bo") # a manager issues; it does not
    except PermissionDenied as refused:
        assert "which user:root-bo does not hold" in str(refused)
```

```python
from sincpro_framework.plugins.auth.grants import GrantChange


@grants.allow
def people_only(change: GrantChange) -> bool:
    """Roles go to people; a service calls with a service token."""
    return change.subject is None or change.subject.startswith("user:")


with security.as_identity(bo_admin):
    try:
        grants.assign("service:exporter", "billing.clerk", tenant="bo")
    except PermissionDenied as refused:
        assert "people_only" in str(refused)
```

### Resolved per call

```python
from sincpro_framework.plugins.auth.grants import RoleMapping, ScopeLimit

grants = Grants(                                     # the same store: the same assignments
    catalog,
    store=store,
    role_mapping=RoleMapping({"app:billing": "billing.clerk"}),        # a Keycloak role
    scope_limit=ScopeLimit({"billing:read": ["billing.*.read"]}, first_party={"billing-web"}),
    entitlements=True,
)

ana = grants.resolve(Identity.user("user:ana", tenant="bo", scopes={"billing:read"})
                     .model_copy(update={"client": "billing-web"}))
assert ana.permissions == {BillingPermission.READ, BillingPermission.ISSUE, BillingPermission.APPROVE}

reports_app = grants.resolve(Identity.user("user:ana", tenant="bo", scopes={"billing:read"})
                             .model_copy(update={"client": "reports-app"}))
assert reports_app.permissions == {BillingPermission.READ}           # what its scope allows
assert reports_app.roles == {"billing.clerk"}       # auth.role("billing.manager") refuses it too

with security.as_system("support takes ana down a level"):
    grants.set_level("user:ana", "invoicing", "billing.clerk", tenant="bo")   # down a level…
    grants.unassign("user:ana", "billing.approver", tenant="bo")
assert grants.resolve(Identity.user("user:ana", tenant="bo").model_copy(
    update={"client": "billing-web"})).permissions == {BillingPermission.READ}   # …at once
```

### Roles defined at runtime

```python
with security.as_system("the platform adds a role every tenant has"):
    grants.define("billing.reviewer", name="Reviewer", grants={BillingPermission.READ})
    try:
        grants.define("billing.clerk", name="Clerk, renamed")
    except InvalidGrant as refused:
        assert "declared in code" in str(refused)

with security.as_identity(bo_admin):            # tenant bo's administrator, its own role
    grants.define("cash.viewer", tenant="bo", implies={"billing.clerk"})
    grants.assign("user:carla", "cash.viewer", tenant="bo")       # held as cash.viewer@bo

carla = grants.resolve(Identity.user("user:carla", tenant="bo").model_copy(
    update={"client": "billing-web"}))                             # first party: no ceiling
assert carla.permissions == {BillingPermission.READ}
assert "cash.viewer@bo" in carla.roles
assert "cash.viewer@bo" in grants.catalog("bo").roles
assert "cash.viewer@bo" not in grants.catalog("pe").roles
assert [one.key for one in grants.defined()] == ["billing.reviewer"]   # every tenant's
assert [one.key for one in grants.defined("bo")] == ["cash.viewer"]   # bo's own
```

A role changes while people hold it: what it grants and implies is theirs from the next call, and
the tokens that carry permissions are refreshed. A change is refused only for what the catalog
itself says:

| Refused | Because |
|---|---|
| a change that leaves somebody holding two roles declared `disjoint` | `assign` would refuse it too; the answer names who |
| the same change on a role every tenant shares, when somebody may hold both | its holders are in every tenant, never listed at once |
| a change that leaves another role impossible to hold | its holders would lose it without anybody deciding so |
| a shared key removed and defined again | assignments of it may be left in any tenant; a tenant's own key is free again once its holders are gone |

## Proposed work

The proposal would allow administrators to edit access rules and explain decisions without deploying application code. Use the configuration and checks described above when integrating the current release. [Issue #451](https://github.com/Sincpro-SRL/sincpro_framework/issues/451)
