---
name: sincpro-framework-tenancy
description: Multi-tenancy with sincpro_framework — every mode (pool, silo, bridge, one deployment per customer, hierarchy); the tenant context (active tenant_id, selected tenant_ids, allowed by Memberships), tenant discriminators derived from an aggregate's field (no base class required), isolation declared or by hand through the injected self.tenancy (@tenancy.isolated, with self.tenancy.isolated(), self.tenancy.repository, self.tenancy.criteria, WhenMissing RAISE/SKIP/SHARED), what a bus does with undeclared use cases (tenancy.on(bus, when_undeclared=WhenUndeclared.ISOLATE/WARN/IGNORE)), @tenancy.required, @tenancy.without_tenant, @tenancy.each_tenant(status=), with_tenant(t, status=) for provisioning/offboarding, with_tenant(dto.company, validated=True) for a tenant the caller sent, allows, cross_tenant, IdentityMemberships (the token's tenants), references checked across tenants from EntityID (refers_across for inter-company links), TenantAdded / TenantStatusChanged / TenantEnteredAcross told to Tenancy(publisher=), put_tenant, Shared.WHEN_EMPTY / READ_ONLY_WHEN_EMPTY, read_by_branches (a company's records in its branches), an immutable tenant on a stored record (mutable=True to move it), identification (ByHeader, BySubdomain, ByDeployment), a resource per tenant (per_tenant), settings per tenant, MembershipRoles, TenantCatalog and its lifecycle, built-in use cases, a cron per company, an event with its company (QueueOptions(trust_context=True)), numbering per company (owned_by=), files per company, SQL recipes (tenant_columns, unique_per_tenant, tenant_foreign_key). Use whenever a task serves several customers/companies/organizations from one service, filters data by tenant, switches tenant, runs work per tenant, or adds a global query filter (DataFilter).
---

# sincpro-framework-tenancy

Tenancy partitions what a bounded context reads and writes by tenant. **Opt-in and standalone**:
a bus without it reads `tenant_id` from its context as always. **Isolation ≠ authorization**: auth
says who may run a use case; tenancy says which rows any use case may touch.

## Setup — once, in infrastructure/

```python
from sincpro_framework.plugins.tenancy import Tenancy, WhenMissing, WhenUndeclared

tenancy = Tenancy(memberships=..., catalog=..., cross_tenant=lambda: auth.allows(P.SUPPORT))
tenancy.discriminator(Invoice, field="company_id")   # declared — never by convention
tenancy.on(billing)            # ISOLATE by default; when_undeclared=WARN / IGNORE
```

The database knows nothing of tenants. **The use case decides** — declared with a decorator, or
**by hand through `self.tenancy`**, the injected dependency: both reach the same use case of
`plugins/tenancy/services`, and an ERP decides much of it by hand. What a use case that declares nothing
gets is the bus's `when_undeclared`: `ISOLATE` (the default — refused only when it touches
something partitioned with no tenant), `WARN` (runs, an undecided partitioned read is logged
once — adopting tenancy in a service that has none), `IGNORE`.

| Need | Declared | By hand |
|---|---|---|
| in its tenant | `@tenancy.isolated` (`when_missing=SKIP` / `SHARED`) | `with self.tenancy.isolated():` · `self.tenancy.repository(repo)` · `self.tenancy.criteria(Invoice, c)` |
| a tenant needed, nothing filtered | `@tenancy.required` | `with self.tenancy.required():` |
| across tenants (logged, with a reason) | `@tenancy.without_tenant(reason=...)` (+ `@auth.requires`) | `with self.tenancy.without_tenant(reason=...):` |
| another tenant / a sub-selection | — | `with self.tenancy.with_tenant(t)` / `with_tenants([...])` — reads are narrowed only by isolation |
| a tenant the caller sent (a DTO's company) | — | `with self.tenancy.with_tenant(dto.company, validated=True)` — judged as an entrance |
| a tenant being set up / taken down | — | `with_tenant(t, status=TenantStatus.PROVISIONING)` |
| once per tenant | `@tenancy.each_tenant(concurrency=, status=)` (answers nothing) | `self.tenancy.each(run, tenants=, status=)` |
| may the caller? | — | `self.tenancy.allows(t)` |
| the catalog, the memberships | built-in `TenantUseCases` (optional) | `self.tenancy.catalog.put(...)`, `self.tenancy.memberships.join(...)` |

## Where it goes

```text
infrastructure/tenancy.py       tenancy = Tenancy(...); tenancy.discriminator(Invoice)
infrastructure/dependencies.py  tenancy: Tenancy            (typing of self.tenancy)
infrastructure/framework.py     auth.on(billing); tenancy.on(billing)   before the bus is built
services/*.py                   @billing.feature(Cmd) + @tenancy.isolated
```

The tenant arrives in the context: a frontend sends it in `sincpro-context`, a service in
`baggage`, auth binds the token's, a queue's message carries it, the code opens
`with self.tenancy.with_tenant(t)`. A caller's tenant is validated against its memberships; the
code's is the code's decision — in a test, `billing.context({...}, kind=EntrypointKind.REST)` plays a
caller. A request that names its tenant for nobody (a sign-in on the subdomain) is in it when the
catalog serves it — auth decides what it may do; a host the catalog does not hold names none, a
header naming one is refused.
`without_tenant` / `each_tenant` never fail for the caller's tenant: one it may not use is
dropped. A project's own port proves itself with `MembershipsContract` / `TenantCatalogContract`;
a port asked on every request goes behind `CachedMemberships(port, ttl=, cache=)` /
`CachedTenantCatalog(...)` — what changes through it is forgotten at once, on every replica
sharing the cache's store. What the framework stores for a caller is partitioned by tenant with
nothing declared: a cached Query's answer (whatever its `QueryCachePolicy`, unless `owned_by=()`
for reference data), `billing.cache`, idempotency records and drafts (tenant and user), pipeline runs.

## Tenancy models — pool, silo, bridge

| Mode | How |
|---|---|
| pool — one table, a discriminator | `tenancy.discriminator(X)` + `@tenancy.isolated` |
| silo — a database, schema or Odoo per customer | `repos = tenancy.per_tenant(build)` with `build` annotated `-> Repository` (or `kind=`) so built-ins take the routed one; `billing.add_dependency("repository", repos.routed())` |
| bridge — pooled and siloed together | `per_tenant(build)` answering the shared resource or a tenant's own |
| one deployment per customer | `Tenancy(identifiers=[ByDeployment()])` |
| a company and its branches | `Tenant(parent=...)` + `Tenancy(hierarchy=True)` — a caller's choice brings its active branches; the code's is exact (`with_tenant(t, branches=True)` for the subtree) |

**Who chooses the tenant** — one order: the code (`with_tenant`) > what the call names (context,
then identifiers) > what was chosen before > the credential's tenant. Judged by the memberships at
every call, and settled before auth decides: permissions are the ones held in the tenant chosen.

| Case | Use |
|---|---|
| the token's tenant is the only one (default) | `IdentityTenant.FIXED`: another named is refused, never ignored |
| the client names another of the person's per call (selector, tabs) | `Tenancy(memberships=, identity_tenant=IdentityTenant.DEFAULT)`; by caller: `identity_tenant=lambda who: ...` |
| the client cannot name it, sessions of a `TokenIssuer` | `Tenancy(sessions=issuer)` + `SwitchTenant` / `self.tenancy.switch_session(t)` |
| … sessions of Keycloak, Entra, Auth0 | `Tenancy(active_tenants=KeyValueActiveTenants())`; `by=RememberedBy.SUBJECT` for every device; an `ActiveTenants` of the project's (`find`, `save`) for its own table |
| a tenancy of the project's own | an adapter injected and called in the use case; or `select_tenants(billing, selection)` (auth's `TenantSelection`) so the guard judges permissions there |

`docs/application_components/identity/choosing.md` — each case, runnable.

Where the tenant comes from when the context names none: `Tenancy(identifiers=[ByHeader(),
BySubdomain("app.sincpro.com"), ByDeployment()])`, or a `TenantIdentifier` of the project's own;
they read `security.credentials` (every wire). A tenant's configuration:
`self.tenancy.settings(Shape, "section")`. A member's role as auth's role:
`GrantResolver(catalog, MembershipRoles(tenancy.memberships, tenancy.catalog))` — roles add up
down the hierarchy. Every tenant at once: `@tenancy.each_tenant(concurrency=8)` — each tenant
commits on its own, so never inside a unit of work that holds the rows they write.

Recipes (`docs/application_components/identity/tenancy.md#recipes`): a cron per company (`@tenancy.each_tenant` on the use
case the cron calls once); an event with its company (`tenant_id` on the event; a queue of the
system's own services: `QueueOptions(trust_context=True)` for messages nobody signed, else a
message with no user is refused — a signed one is always judged by its identity); numbers per company (`DatabaseNumbering(..., owned_by=[ContextKey.TENANT_ID])`); files
per company (`per_tenant(lambda t: ObjectStorage(S3CompatibleObjectStore(..., prefix=f"{t.id}/"), secret))`);
provisioning (`@tenancy.each_tenant(status=TenantStatus.PROVISIONING)`); every tenant's own
database migrated (`tenancy.migrations(migrations_of).upgrade()`, or the migrations command line
with `tenants=` and `--every-tenant`) — one tenant that stops never stops the others.

## Rules

- **Never filter by tenant by hand** with a value of the DTO: it is forgeable, and a forgotten
  read leaks. Declare `@tenancy.isolated`, or use `self.tenancy.criteria`. A company the caller
  sends is switched to with `validated=True`.
- **Who reads, who writes** is declared per aggregate: `shared=Shared.WHEN_EMPTY` (no company:
  read and written by every company — ERP master data), `Shared.READ_ONLY_WHEN_EMPTY` (a
  platform's catalog: read by all, written only across tenants), `read_by_branches=True` (a
  company's chart of accounts read in its branches, written only by it).
- **The tenant of a stored record is immutable**: setting its tenant field inside an isolation is
  `TenantNotAllowed`; a move is `without_tenant(reason=...)`, or `mutable=True` on the aggregate.
- **The token as the only word**: `Tenancy(memberships=IdentityMemberships())` — a token of no
  tenant names none; `claim="organization"` for a token that lists several.
- **Ask it what it decided**: `tenancy.describe()` (every use case and aggregate, as auth's
  `describe()`); a test asserts `tenancy.find_problems() == []`. Each use case's span carries
  `sincpro.tenancy`; every wire publishes it as `x-sincpro-tenancy` (OpenAPI, OpenRPC, MCP
  `_meta`) and `tenancy` on the manifest.
- **Prove the isolation in CI**: a test class inherits `TenantIsolationContract`
  (`sincpro_framework.test_environment.unit`) with `make_bounded_context()` and `seed(billing, tenant) -> [ids]`; every
  read of the bus runs as each tenant, every `Get`/`GetMany` names the other's records —
  `reads` / `reads_of` add the reads that take arguments.
- **Two companies in one write** is an ApplicationService: one unit of work,
  `with self.tenancy.with_tenant(sale.buyer_company)` — the company the data names, never the
  DTO's —, the link declared with `refers_across`.
- **A record points only at what its tenant reaches**: every `EntityID[X]` of a partitioned `X`
  (its own, a shared one, its company's when read by branches) — judged at the commit;
  `InvalidValue` on the field otherwise. An inter-company link:
  `tenancy.discriminator(Purchase, refers_across=["source_sale_id"])`.
- **What happened to a tenant is told** to `Tenancy(publisher=...)`: `TenantAdded`,
  `TenantStatusChanged` (provisioning listens), `TenantEnteredAcross` (support let in by
  `cross_tenant` or a support access — with its reason and end), `SupportAccessOpened/Closed`.
  Write tenants with `self.tenancy.put_tenant(...)` or the built-in `PutTenant` — `catalog.put`
  by hand tells nobody.
- **Support for one customer, for a while**: `Tenancy(support=SupportAccesses(store))` +
  `self.tenancy.open_support_access(tenant, reason, lasting=)` (or the built-in
  `OpenSupportAccess`, guarded by auth): the caller enters that tenant only until it ends;
  `cross_tenant` is the blanket "any tenant, always".
- **A value per company** (Odoo's company-dependent) is a `ByTenant[T]` field
  (`from sincpro_framework.ddd import ByTenant`, column `TypedJson(ByTenant[T])`): `.current` /
  `.set(v)` in the tenant in play; answers carry that tenant's value only; criteria filter and
  order by it — never a child table per company, never picking the value by hand.
- **A member who leaves** is `self.tenancy.leave(subject, tenant)` or `LeaveTenant`: with
  `Tenancy(sessions=issuer)` its sessions in that tenant are signed out at once
  (`TokenIssuer.revoke_subject(subject, tenant=)`); and a person moves their
  own session with `self.tenancy.switch_session(tenant)` or `SwitchTenant` — from the next call on,
  with the token the client already has, whatever the client (`TokenIssuer.switch_tenant`; a
  client that knows the tenants may use `issuer.refresh(token, tenant=...)`). Declare the use case
  that answers `SwitchTenant` `@tenancy.without_tenant(reason=...)`, or a caller whose tenant was
  suspended cannot choose another.
- **A tenant is whatever has its own data and credential**: two systems of one company, each with
  its key, are two tenants (`placement`, `settings`, `parent` = the company).
- **The nearest declaration wins; no declaration inherits.** A nested use case runs isolated
  inside an isolated one; alone, it gets the bus's `when_undeclared`. One `Tenancy` per bounded
  context or one shared — both hold: a use case of another context, called inside an isolation,
  is narrowed by what its own context partitions too.
- **A record is everyone's only because the code says so** (`without_tenant`, or
  `WhenMissing.SHARED` with no tenant): several tenants selected and none active is
  `TenantRequired` on create, an aggregate shared when empty included.
- **Step out by declaration, never by habit.** An entity is shared until declared (`shared(X)` to
  silence the log about a `tenant_id` nobody declared); a crossing is `without_tenant(reason=)`.
  A bus where most use cases cross has no isolation: `ISOLATE` plus a few declared crossings.
- **The tenant travels, the isolation does not.** Each bus declares its own.
- **Another tenant's record is never found by id**; a record that *names* another tenant is
  `TenantNotAllowed` on save — judged by its own field, stored or not, so nothing stored is told.
- **Tables**: `*tenant_columns()`, `unique_per_tenant("number")`, `tenant_foreign_key(...)`.
- **Never `without_tenant` to silence `TenantRequired`**: name the tenant, or
  `when_missing=WhenMissing.SHARED` for what is public.
- **No bare `threading.Thread`** inside an isolated use case: `ContextExecutor` carries it.
- **Never a client per call** for a tenant's database or Odoo: `tenancy.per_tenant(build)`.
- **Global query filters of any kind** are `DataFilter`s: `DataFilters.applied(...)` for a block,
  `Database(filters=...)` for every read of a store, `DataFilters.disabled(name)`.

## Read

`docs/application_components/identity/tenancy.md` (the component), `docs/core/persistence/access.md` (the mechanism).
