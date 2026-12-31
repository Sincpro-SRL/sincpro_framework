# Roles and permissions

A use case says which permission it asks for. Who has it is another question, and `Grants` answers it: the
roles of a service, who holds each one in each company, and what they may do right now. An administrator
changes it on a screen, with no new version of the service.

## The problem: who may approve a payment

Ana sells. In December she also approves the payments, because the manager is on holiday. In the other company
of the group she only looks. With an `is_manager` on the user, December means giving her everything, in both
companies, and remembering to take it back in January. With the list of permissions written on each person,
nobody can say who approves payments without reading the whole table, and a new permission has to be given
person by person.

And somebody gives those roles. If a clerk with access to that screen may give any role, the clerk may give
themselves the manager's.

## The engineering concept

- [Role-based access control](https://csrc.nist.gov/projects/role-based-access-control): people hold roles,
  roles hold permissions, and what the code asks for is the permission. The standard adds two things. A role
  may **contain** another one. And two roles may be **incompatible**, so that who orders a payment is never who
  approves it.
- What was given is data, and what a role means is code. The first changes every day, the second is reviewed
  as any other line.
- [Least privilege](https://owasp.org/www-project-proactive-controls/): an application that acts for a person
  has what it was allowed and no more, even when the person has more.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| Groups of [Django](https://docs.djangoproject.com/en/stable/topics/auth/default/) | Tables of groups, permissions and users | It is there from the first day. Everything is data: a group edited by mistake changes the system, and there are no companies |
| Groups of Odoo | Groups that contain others, shown as levels of each application | An administrator understands it. The same levels are edited as records |
| The roles of an identity provider, as Keycloak | They travel in the token | One place for every application. A change waits until the token ends |
| An engine of policies: [Casbin](https://casbin.org/docs/overview), [OpenFGA](https://openfga.dev/docs/fga) | Each question goes to an engine with rules or relations as data | It expresses anything. It is one more language and one more service to have |

## How Sincpro does it, and why

- **The catalog is code.** A permission is written next to the use cases that ask for it, and the roles beside
  them. A change to what a role means is reviewed as any other.
- **Who holds what is data, for each company.** Only what was given is stored. What a role contains is worked
  out in each call, so a role that changes, changes for everybody who holds it.
- **A role may be a level.** *No access*, *clerk*, *manager*: of each privilege a person has one level, and
  each contains the one below.
- **Nobody gives what they do not have.** An administrator gives and takes back only in their own company, only
  what they hold, and never to themselves. A project adds rules of its own with `@grants.allow`.
- **A company may have roles of its own**, made on the screen from permissions the code declares.
- **What a company did not buy does not run.** An `Entitlement` holds back the permissions of what is paid
  apart, whoever has the role.
- **An application has what its scopes say.** `ScopeLimit` cuts what the person has down to what they let that
  application do.
- **Each change is told**, as an event with who did it.

```mermaid
flowchart LR
    Token["Who is calling:<br/>user:ana, in company bo"] --> Resolve["grants.resolve"]
    Given[("What was given:<br/>data, by company")] --> Resolve
    Catalog["The catalog:<br/>code, and roles made on the screen"] --> Resolve
    Resolve --> Closure["Her roles,<br/>with what each contains"]
    Closure --> Bought["minus what the company<br/>did not buy"]
    Bought --> Scopes["minus what the application<br/>was not allowed"]
    Scopes --> May["Her permissions, for this call"]
    May --> Case["@auth.requires(ISSUE)"]
```

## Executable example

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

### Give a role, for a day

```python
from datetime import UTC, datetime, timedelta

from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.plugins.auth import Identity, InvalidGrant, PermissionDenied, security
from sincpro_framework.plugins.auth.grants import Grants

store = InMemoryKeyValue()                        # with none given, the context's: Redis
grants = Grants(catalog, store=store)

with security.as_system("the platform opens company bo"):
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
assert grants.assignments_of("user:ana", "pe") == []            # nothing in the other company
```

### Nobody gives what they do not have

```python
bo_admin = Identity.user(
    "user:root-bo", tenant="bo", roles={"billing.clerk"}, permissions={BillingPermission.READ},
)                                                   # the administrator of bo: a clerk
with security.as_identity(bo_admin):
    grants.assign("user:bea", "billing.clerk", tenant="bo")       # it holds the role it gives
    try:
        grants.assign("user:bea", "billing.manager", tenant="bo") # a manager issues; it does not
    except PermissionDenied as refused:
        assert "which user:root-bo does not hold" in str(refused)
```

A rule of the project's own is one more yes that is needed:

```python
from sincpro_framework.plugins.auth.grants import GrantChange


@grants.allow
def people_only(change: GrantChange) -> bool:
    """Roles go to people. A service calls with a token of a service."""
    return change.subject is None or change.subject.startswith("user:")


with security.as_identity(bo_admin):
    try:
        grants.assign("service:exporter", "billing.clerk", tenant="bo")
    except PermissionDenied as refused:
        assert "people_only" in str(refused)
```

### What they may do, in each call

```python
from sincpro_framework.plugins.auth.grants import RoleMapping, ScopeLimit

grants = Grants(                                     # the same store: what was given is there
    catalog,
    store=store,
    role_mapping=RoleMapping({"app:billing": "billing.clerk"}),        # a role of the provider's token
    scope_limit=ScopeLimit({"billing:read": ["billing.*.read"]}, first_party={"billing-web"}),
    entitlements=True,
)


def calling_from(client: str) -> Identity:
    asked = Identity.user("user:ana", tenant="bo", scopes={"billing:read"})
    return grants.resolve(asked.model_copy(update={"client": client}))


ours = calling_from("billing-web")
assert ours.permissions == {BillingPermission.READ, BillingPermission.ISSUE, BillingPermission.APPROVE}

somebody_elses = calling_from("reports-app")
assert somebody_elses.permissions == {BillingPermission.READ}     # what she let it do
assert somebody_elses.roles == {"billing.clerk"}

with security.as_system("support takes ana down a level"):
    grants.set_level("user:ana", "invoicing", "billing.clerk", tenant="bo")
    grants.unassign("user:ana", "billing.approver", tenant="bo")
assert calling_from("billing-web").permissions == {BillingPermission.READ}       # from this call on
```

### The roles that a token brings

Who issues the token writes them. With nothing said, one that is called as a role of the catalog **is** that
role. When somebody else issues it, a `RoleMapping` says which ones count here, and as what.

```python
eva = Identity.user("user:eva", tenant="bo", roles={"app:billing", "billing.manager"})     # her token's

assert BillingPermission.ISSUE in Grants(catalog, store=store).resolve(eva).permissions    # by its name

mapped = Grants(catalog, store=store, role_mapping=RoleMapping({"app:billing": "billing.clerk"}))
assert mapped.resolve(eva).permissions == {BillingPermission.READ}       # what the mapping names, alone
```

### A role made on the screen

```python
with security.as_system("the platform adds a role that every company has"):
    grants.define("billing.reviewer", name="Reviewer", grants={BillingPermission.READ})
    try:
        grants.define("billing.clerk", name="Clerk, renamed")
    except InvalidGrant as refused:
        assert "declared in code" in str(refused)

with security.as_identity(bo_admin):                 # the administrator of bo, a role of its own
    grants.define("cash.viewer", tenant="bo", implies={"billing.clerk"})
    grants.assign("user:carla", "cash.viewer", tenant="bo")

carla = grants.resolve(Identity.user("user:carla", tenant="bo").model_copy(
    update={"client": "billing-web"}))
assert carla.permissions == {BillingPermission.READ}
assert "cash.viewer@bo" in carla.roles                # held with the name of its company
assert "cash.viewer@bo" in grants.catalog("bo").roles
assert "cash.viewer@bo" not in grants.catalog("pe").roles
assert [one.key for one in grants.defined()] == ["billing.reviewer"]    # of every company
assert [one.key for one in grants.defined("bo")] == ["cash.viewer"]     # of bo
```

## Reference

### The catalog

| Name | What it is |
|---|---|
| `Role(key, name, grants, implies, privilege, sequence, disjoint)` | What it gives, which ones it contains, the level it is, and which ones nobody holds with it |
| `Privilege(key, name, category, placeholder)` | A choice on the screen with its levels, from *no access* up |
| `Category(key, name)` | A group of choices |
| `Entitlement(key, name, gates)` | What a company buys, and the permissions it holds back |
| `GrantCatalog(roles, entitlements)` | All of it, checked when it is built. `.permissions_of(roles)`, `.conflicts(roles)`, `.level_of(privilege, roles)`, and `.describe()` for the screen |
| `RolePermissions({role: permissions})` | The short form: a table, with no catalog and nothing to administer |

### `Grants`

| Operation | |
|---|---|
| `assign(subject, role, tenant, until)`, `unassign(subject, role, tenant)` | Gives a role, for a while or until it is taken back |
| `set_level(subject, privilege, role, tenant)` | One level of a privilege in place of the one there was. `None`: no access |
| `entitle(tenant, entitlement)`, `withdraw(tenant, entitlement)` | What a company bought. Only the platform says it |
| `define(key, tenant, name, grants, implies, …)`, `remove(key, tenant)` | A role made at runtime: of one company, or of all of them with no `tenant` |
| `resolve(identity)` | The identity with its roles and permissions. What a provider calls: `JwtProvider(…, resolvers=[grants])` |
| `catalog(tenant)`, `defined(tenant)`, `problems(tenant)`, `assignments_of(subject, tenant)` | What an administration screen shows |
| `@grants.allow` | A rule over each change: a `GrantChange` with its `actor`, `action`, `subject`, `role` and `tenant` |

### Options

| `Grants(catalog, …)` | With none given |
|---|---|
| `store`, or a part of it: `assignments`, `definitions`, `revocations` | The store of the [context](../../core/context.md#store-sections), section `auth`. `DatabaseGrants` puts what was given in tables of the project |
| `administration` | `DelegatedAdministration()`: as above. `DelegatedAdministration(superadmin=…)` names who administers every company; `UnrestrictedAdministration()` lets who reaches the screen give anything |
| `role_mapping` | A role of the token counts by its name: one that is called as a role of the catalog is that role. With a `RoleMapping`, only the ones it names, as what it says |
| `scope_limit`, `entitlements` | Scopes cut nothing, and nothing is held back |
| `publisher` | Changes are not told. With one: `RoleAssigned`, `RoleUnassigned`, `LevelChanged`, `RoleDefined`, `RoleChanged`, `RoleRemoved`, `TenantEntitled`, `EntitlementWithdrawn` |
| `check_interval` | A replica reads the roles made on another one within a second |

### When a role changes and people hold it

What it gives is theirs from the next call. A token that carries its permissions inside is refused, and its
client renews it. The change itself is refused only for what the catalog says:

| Refused | Because |
|---|---|
| A change that leaves somebody with two roles that are `disjoint` | `assign` would refuse it too. The answer says who |
| The same, on a role of every company, when somebody may hold both | Its holders are in every company, and are never listed at once |
| A change that leaves another role impossible to hold | Who holds it would lose it with nobody deciding so |
| A role of every company, removed and defined again | What was given of it may be left somewhere. A company's own is free again when nobody holds it |

## What it does not do

- **It says nothing of the state of a record.** Whether this invoice may still be cancelled is a rule of the
  [domain](../../core/domain.md). Which invoices are seen, of [row and field rules](../../core/persistence/access.md).
- **It does not sign anybody in.** It receives who is calling from [authentication](authentication.md).
- **It makes no permission up.** On the screen, roles are made of the permissions the code declares.
- **It does not know which roles of a token are yours.** Who issues the token writes them, and one that is
  called as a role of the catalog is that role. When somebody else issues it, `RoleMapping` says which ones
  count here.

[Grants](../../../sincpro_framework/plugins/auth/grants/entrypoint/grants.py) ·
[Catalog](../../../sincpro_framework/plugins/auth/grants/domain/catalog.py) ·
[Tests](../../../tests/plugins/auth/test_grants_facade.py) ·
[Roles made at runtime](../../../tests/plugins/auth/test_runtime_roles.py) ·
[Authorization, from the start](README.md)
