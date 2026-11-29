# Tenancy — many customers, one service, none seeing another

`sincpro_framework.tenancy` serves many tenants — customers, companies, organizations — from one
service: which tenant a call works in, who may name it, what each use case reads and writes, and
where each tenant's data lives. It is opt-in and stands alone: a bus without it reads `tenant_id`
from its context as always, and a project with a multi-tenancy of its own keeps it.

## What it is

| Idea | What it says | Where it lives |
|---|---|---|
| **Tenant context** | the tenants an execution works in | the execution context: `tenant_id` (active), `tenant_ids` (selected); allowed by `Memberships` |
| **Identification** | where the tenant comes from when the context names none | `TenantIdentifier`s: a header, a subdomain, the deployment, a project's own |
| **Tenant discriminator** | the field that partitions an aggregate | declared: `tenancy.discriminator(Invoice)`, or the `TenantOwnedMixin` recipe |
| **Isolation** | reads narrowed, new records stamped, writes outside *not found* | the execution context, applied by the use case that asks for it |
| **Placement** | where a tenant's data lives — its database, its Odoo | `Tenant.placement`, read by `tenancy.per_tenant(build)` |

| Set | Key | Meaning | Who says it |
|---|---|---|---|
| active | `tenant_id` | where a write goes | the caller or an identifier, validated |
| selected | `tenant_ids` | what a read sees (`IN`) | the caller, validated; a company's branches with it |
| allowed | — | what the caller may select | `Memberships` — or anything, for whom `cross_tenant` says |

## The modes

| Mode | What it is | How |
|---|---|---|
| **pool** | every tenant in the same tables, told apart by a field | `@tenancy.isolated` over a declared discriminator |
| **silo** | each tenant its own database, schema, Odoo or bucket | `tenancy.per_tenant(build)` — `.routed()` behind the bus's `repository` |
| **bridge** | pooled tenants and siloed ones in one service | `per_tenant(build)` whose `build` answers the shared resource or a tenant's own |
| **one deployment per customer** | the whole deployment is one tenant | `Tenancy(identifiers=[ByDeployment()])` |
| **hierarchy** | a company and its branches, a reseller and its customers | `Tenant.parent` + `Tenancy(hierarchy=True)` |

## Where it goes in a service

The same places auth takes, and nothing in the database:

```text
domains/billing/
  infrastructure/
    tenancy.py         tenancy = Tenancy(...); tenancy.discriminator(Invoice)
    dependencies.py    BillingDependencyContextType: tenancy: Tenancy      (typing only)
    framework.py       auth.on(billing); tenancy.on(billing)               before the bus is built
  services/
    issue_invoice.py   @billing.feature(CommandIssueInvoice) + @tenancy.isolated
```

```python
tenancy = Tenancy(
    memberships=DatabaseMemberships(database, membership_table("membership", metadata)),
    catalog=DatabaseTenantCatalog(database, tenant_table("tenant", metadata)),
    identifiers=[ByHeader(), BySubdomain("app.sincpro.com")],
    cross_tenant=lambda: auth.allows(Platform.SUPPORT),
)
tenancy.discriminator(Invoice, field="company_id")
tenancy.shared(Currency)
tenancy.on(billing)                  # or on(billing, isolated=True): isolated unless said
```

`tenancy.on(bus)` injects `self.tenancy`; declaring `tenancy: Tenancy` in the dependency context
types it. A hook, an interceptor or an adapter reads the tenant with `use_context()` and inherits
the isolation of the use case it runs in.

## How the tenant arrives

First what the context already names, then the identifiers in order:

| Who | How |
|---|---|
| a frontend | its tenant selector writes `tenant_id` (or `tenant_ids`) in the `sincpro-context` header it sends back — what `to_client()` gave it |
| a service | `baggage: tenant_id=acme`, or the whole context through `remote_execution` |
| a token | auth binds the identity's tenant (`ClaimMapping(tenant="org_id")`) |
| a queue | the producer's context in the message's headers; an event names its own tenant |
| the code | `with self.tenancy.with_tenant(t):`, `bus.context({"tenant_id": t})` |
| a header | `ByHeader("x-tenant-id")` — a mobile app, a script, a partner's integration |
| a domain | `BySubdomain("app.sincpro.com")`, `ByHost(r"(?P<tenant>…)\.example\.com")` — any case; a pattern without the `tenant` group is refused when built |
| the deployment | `ByDeployment()` — `TENANT`, or `tenant` in `OTEL_RESOURCE_ATTRIBUTES` |
| anything else | a `TenantIdentifier` of the project's own: `identify() -> str \| None` |

Identifiers read `security.credentials` — what arrived with the call, on every wire (REST,
FastAPI, JSON-RPC, gRPC, MCP, a queue, the remote bus), whether or not anything guards the bus.
What a caller sends — the context or a header — is validated against its memberships; what the
code says and the deployment's tenant are decisions, not claims. A request that names its tenant
for nobody — a sign-in, a public page on the tenant's subdomain — is in that tenant when the
catalog serves it, and auth decides what it may do there; with no catalog to judge it, it is
refused as a tenant named in the context is. A host the catalog does not hold (`www`) names
none, and the next identifier is asked; a header naming one it does not hold is refused — a typo
never lands in another tenant. An identifier of the project's own says which it is with
`ignores_unknown`.

## The use cases, and their doors

Every behaviour is **one use case** in `tenancy/services`. A decorator declares it for a whole
use case of the bus; a `with` runs it for a block; `self.tenancy` reaches it from a handler — the
same code behind each door.

| Use case | What it does | On a use case | In a block, or asked |
|---|---|---|---|
| **isolation** | reads narrowed to the selected tenants, new records stamped with the active one, a write outside *not found* | `@tenancy.isolated` | `with self.tenancy.isolated():` · `self.tenancy.repository(repo)` · `self.tenancy.criteria(X, c)` |
| **a tenant required** | refused before it runs without an active tenant; nothing filtered | `@tenancy.required` | `with self.tenancy.required():` |
| **crossing tenants** | the isolation off, by name, logged | `@tenancy.without_tenant(reason=...)` | `with self.tenancy.without_tenant(reason=...):` |
| **switching tenant** | another tenant, or a sub-selection — exact, or with its branches | — | `with self.tenancy.with_tenant(t):` · `with_tenants([...], branches=True)` |
| **every tenant** | once per active tenant of the catalog, each in its own — several at once each in a transaction of its own; a failure never stops the others, a `ProgrammingError` stops what has not started | `@tenancy.each_tenant(concurrency=N)` | `self.tenancy.each(run, concurrency=N)` |
| **a resource per tenant** | the active tenant's database, Odoo, client | — | `tenancy.per_tenant(build).current` · `.of(t)` · `.routed()` |
| **the tenant's settings** | how the active tenant is configured, typed — `TenantRequired` with no active tenant, never a default taken for a tenant's own | — | `self.tenancy.settings(Shape, section)` |
| **who may** | asked without raising | — | `allows(t)` · `allowed` · `active` · `selected` · `tenant()` |

What an isolated use case does with **no tenant** is `when_missing` — auth's `when_denied`, for
tenants:

| `WhenMissing` | No tenant named |
|---|---|
| `RAISE` (default) | `TenantRequired` |
| `SKIP` | the use case does not run and answers `None` — an optional step (a use case only: a block cannot skip its own body) |
| `SHARED` | only what belongs to no tenant is read; a new record belongs to none — a public catalog |

```python
@billing.feature(CommandIssueInvoice)
@tenancy.isolated
class IssueInvoice(Feature): ...                       # stamped; reads only its tenant

@billing.feature([QueryGetInvoice, QueryListInvoices])
@tenancy.isolated
class InvoiceReads(EntityReads[Invoice]): ...           # Get, Search, Edit… nothing overridden

class OverdueInvoices(Feature):
    def execute(self, dto):
        rates = self.repository.fetch_all(ExchangeRate)      # not isolated
        with self.tenancy.isolated():                        # the tenant's only
            return self.repository.fetch_all(Invoice, overdue)

class InvoiceTotals(Feature):                                # the condition in sight
    def execute(self, dto):
        criteria = self.tenancy.criteria(Invoice, dto.criteria)
        return self.repository.measures(Invoice, criteria, total=("sum", "total"))

@tenancy.without_tenant(reason="consolidated report")       # auth decides who may
class ConsolidatedReport(ApplicationService): ...

@tenancy.each_tenant(concurrency=8)
@tenancy.isolated
class NightlyDunning(ApplicationService): ...               # every customer, eight at once
```

## A resource per tenant — the silo and the bridge

```python
def repository_of(tenant: Tenant) -> Repository:
    return Repository(Database(tenant.placement["url"]))

repositories = tenancy.per_tenant(repository_of, max_tenants=128)
billing.add_dependency("repository", repositories.routed())   # the use cases do not change

odoo = tenancy.per_tenant(lambda t: OdooClient(**t.placement), close=OdooClient.close)
odoo.current.search_read(...)                                 # the active tenant's Odoo
```

A schema per tenant is the same `build`, one database each with SQLAlchemy's schema map:

```python
def schema_of(tenant: Tenant) -> Repository:
    schema = {"schema_translate_map": {None: tenant.placement["schema"]}}
    return Repository(Database(url, execution_options=schema, pool_size=2))
```

One instance per tenant and placement: a placement the catalog changed builds anew on the next
call, and the least recently used is let go past `max_tenants` (closed with `close` — a close
that raises is logged, never failing the call). A bridge is
a `build` that answers the shared repository for a pooled tenant and its own for a siloed one —
a build may ask for another tenant's resource, never in a circle. The routed stand-in answers
`isinstance` for the class `build` is annotated to answer (`-> Repository`), or `kind=` for a
lambda, so `EntityReads` and `tenancy.repository(...)` take it; what Python asks of the object
itself — a copy, a container's `__IS_PROVIDER__` — never builds anything. Migrating every
tenant's database is a run per tenant:

```python
def migrate() -> None:
    chain = ContextMigrations("billing", Path("domains/billing/entrypoints/migrations"))
    chain.store("main", AlembicEngine(billing_tables, repositories.current.database))
    Migrations([chain]).upgrade()

tenancy.each(migrate)                                         # every active tenant
```

## A company and its branches

```python
catalog.put(Tenant("acme"))
catalog.put(Tenant("acme-sur", parent="acme"))
tenancy = Tenancy(memberships=..., catalog=catalog, hierarchy=True)
```

What a caller selects is widened: choosing `acme` selects its active branches with it — reads
see them all, writes go to the active one — and a member of `acme` may select `acme-sur`. A
suspended branch never blocks its company: it is left out, with what hangs from it. What the
code names is exact — a run per tenant (`each`) never processes a branch twice — and asks for
the subtree when it wants it:

```python
with self.tenancy.with_tenant("acme", branches=True):    # acme and its active branches
    ...
```

The catalog answers the subtree in one statement (`DatabaseTenantCatalog.descendants`, a
recursive CTE). A suspended company takes its branches out with it, as a suspended branch takes
what hangs from it. `MembershipRoles(memberships, catalog)` gives auth the member's roles, a
branch adding its company's. A hierarchy is read from the catalog: `hierarchy=True` without one
is refused when `Tenancy` is built.

## The settings of a tenant

```python
class InvoicingSettings(DataTransferObject):
    series: str = "F"
    copies: int = 1

self.tenancy.settings(InvoicingSettings, "invoicing").series   # from Tenant.settings, typed
```

Defaults where the tenant says nothing. Placement and settings are JSON, written as every
message of the framework is: a `Decimal` or a date as its text — the typed read gives it back —,
a secret as the value it holds; every catalog, the one in memory included, hands back the same. What a tenant is *entitled* to — a plan's features — is auth's
(`GrantStore.entitle`); how it is *configured* is here.

## A member's role is its role in auth

```python
GrantResolver(grant_catalog, MembershipRoles(tenancy.memberships, tenancy.catalog))
```

Who belongs where, and with which role, is written once — in the memberships — and auth reads
the roles of the tenant the identity acts in. Roles add up down the hierarchy, as role
assignments on a scope do: a company's admin is an admin in every branch, whatever membership it
also holds there.

## The rules

| Rule | What it means |
|---|---|
| **The nearest declaration wins** | an isolated use case calling one `without_tenant` → that one reads every tenant; a crossing one calling an isolated one → that one is isolated |
| **No declaration inherits** | a use case that declares nothing, called inside an isolated one, is isolated; called alone, tenancy does not touch it — on a bus `isolated=True`, the use cases nobody wrapped are isolated |
| **The tenant travels; the isolation does not** | another service, a queue, a consumer of events receives `tenant_id`, validated at its entrance; whether it isolates is its own use case's declaration |
| **The caller is judged, the code decides** | a tenant a caller sends — in the context or a header — is validated against its memberships (an anonymous caller names none in the context; the request's own tenant is the catalog's to judge for it); what the code sets is the code's decision |
| **A use case that names its own tenants is never refused for the caller's** | `without_tenant` and `each_tenant` run without a tenant the caller may not use — dropped, logged; a use case that works in it is refused |
| **Validated once per execution, cached never across** | a nested call in the same tenants is not validated again; a member taken out of a tenant, or a tenant suspended, is refused from the next request on; nothing is written before it passed, and outside an execution — a project's own route — it is validated at each read and kept nowhere |
| **What is mine and what is not** | another tenant's record is *not found* — never told apart from one that does not exist |
| **Only a new record is stamped** | editing a shared record inside a tenant never moves it |
| **Declared, never by convention** | a `tenant_id` nobody declared is a field like any other |
| **Threads and tasks inherit it** | `ContextExecutor`, `ContextThread`, `aio` copy the context; a bare `threading.Thread` does not |

## The rest of the framework

| Piece | With tenancy |
|---|---|
| Repository, `EntityReads`, `Edit`, `Import`, `Export`, a nested Feature, a plain session | read through the isolation the use case asked for ([data filters](../persistence/data-filters.md)); an upsert never takes a key another tenant holds — `text()` is not filtered |
| Tables | `tenant_columns()`, `unique_per_tenant("number")`, `tenant_foreign_key(...)`; `tenant_table`, `membership_table` — Alembic picks them up |
| Domain events | an event base that declares `tenant_id` is stamped and filtered; `event_table(..., *tenant_columns())`; the envelope carries the event's own tenant |
| External keys | `ExternalKey.scope` is the tenant: two tenants importing the same file never collide |
| Query cache, drafts, `bus.cache`, idempotency, pipeline runs | owned by tenant |
| Rate limits | `RateLimiter("orders", 100, per=timedelta(minutes=1), by="tenant_id")` — one tenant never spends another's |
| Observability | `tenant` on every log, span, error and metric series; a crossing is logged with its reason |
| Auth | `acting_tenant(identity)` for requirements, roles per tenant, entitlements, outgoing credentials; `cross_tenant` is auth's answer, asked by tenancy; `MembershipRoles` |

## Built-in use cases

```python
class QueryMyTenants(GetTenantContext): ...
class CommandPutTenant(PutTenant): ...

@accounts.feature([QueryMyTenants, CommandPutTenant])
class Tenants(TenantUseCases): ...
```

`GetTenantContext` (a frontend's tenant selector), `ListTenants`, `PutTenant` (adds a tenant, or
changes what it names: left out or null keeps — whatever a wire sends —, `""` and `{}` clear,
`parent=""` takes a branch out of its company), `ListTenantMembers`, `JoinTenant`, `LeaveTenant`.

## Testing

```python
with billing.context({"user_id": "ana", "tenant_id": "acme"}, kind=EntrypointKind.REST):
    billing(QueryListInvoices())                  # validated as a request would be

with tenancy.with_tenant("acme"), tenancy.isolated():
    repository.save(Invoice(...))                 # arranging data of one tenant
```

`bus.context(...)` in a test is the code speaking: pass `kind=EntrypointKind.REST` to play a
caller. A project's own `Memberships` or `TenantCatalog` proves itself by inheriting
`MembershipsContract` / `TenantCatalogContract` (`sincpro_framework.runtime.testing`).

## Extending it

- **Ports.** `TenantIdentifier` (`identify`), `Memberships` (`tenants_of`) and `TenantCatalog`
  (`get`, `ids`) are the contract; `join`, `leave`, `put`, `children` are optional. An identity
  provider's organizations, an Odoo's `company_ids`, a control plane — each an adapter.
- **A rule of the project's own.** `tenancy.discriminator(Project, criteria=lambda tenants: ...)`.
- **Below it.** `TenantFilter` is a `DataFilter`; `DataFilters.applied(...)` applies any filter to
  a block, and a store may hold filters of its own.
- **A multi-tenancy of your own.** Use none of this: the context keys stay.

## Mistakes an agent makes

- **Filtering by tenant by hand** with a value of the DTO: forgeable, and the read it forgets
  leaks. Declare `@tenancy.isolated`, or write it out with `self.tenancy.criteria(...)`.
- **A `tenant_id` field with no declaration**, expecting it filtered. Nothing is by convention:
  `tenancy.discriminator(Invoice)` or `TenantOwnedMixin`.
- **`without_tenant` to "fix" a `TenantRequired`.** It reads every tenant; name the tenant, or use
  `when_missing=WhenMissing.SHARED` for what is public.
- **Building a client per call** for a tenant's Odoo or database: `tenancy.per_tenant(build)`
  holds one per tenant and lets it go.
- **`@tenancy.each_tenant` on a use case that answers something.** It answers nothing; an answer
  per tenant is `self.tenancy.each(run)`.
- **`each(run, concurrency=8)` inside an open `repository.context()`.** Concurrent tenants run on
  threads, each in a transaction of its own, outside the caller's — they never share its session,
  and they wait for what it locked. One at a time (the default) stays inside it.
- **A bare `threading.Thread` inside an isolated use case.** It starts with no context, so with no
  isolation: `ContextExecutor` / `ContextThread`.
- **Expecting another service to be isolated because this one is.** The tenant travels; each bus
  declares its own isolation.

## Why it is this shape

- **Isolation is not authorization.** Auth says who may run a use case; tenancy which rows it
  touches. `cross_tenant` and `MembershipRoles` are where they meet.
- **The use case decides, the framework executes.** The database holds no tenant rule;
  SQLAlchemy applies the isolation a use case asked for to every statement it runs
  (`with_loader_criteria`, manifesto §25) — nested calls and plain sessions included.
- **One use case per behaviour, many doors.** A decorator, a block and `self.tenancy` never
  disagree, because they are the same code.
- **Refused, never widened.** No tenant named is `TenantRequired`; reading across tenants is asked
  by name and logged.

Not yet: Postgres row-level security as a second line (#345), switching tenant within a session
of the token issuer (#348).
