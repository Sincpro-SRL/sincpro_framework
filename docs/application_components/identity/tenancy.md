# Tenancy

Tenancy defines which tenant operates in a call, which tenants the identity is allowed to
select, and how records and dependencies are scoped to that selection. A selected company
is execution data. The tenancy policy gives that data meaning for authorization and reads
or writes.

## The problem: one deployment, many companies

A Bolivian ERP serves a group of companies and, later, outside customers. Every invoice belongs
to one company. A filter written in each endpoint leaks the first time someone adds an endpoint
and forgets it; an analyst's export across companies needs an explicit, auditable way out; and a
large customer asks for its own database. The same code has to serve all three placements.

## The engineering concept

Multi-tenancy isolates tenants that share a system. The industry names three placements
([AWS SaaS Lens, tenant isolation](https://docs.aws.amazon.com/wellarchitected/latest/saas-lens/tenant-isolation.html)):

| Model | Placement | Isolation |
|---|---|---|
| **Pool** | Every tenant in the same tables, a discriminator column (`tenant_id`) | Enforced by the application on every query |
| **Silo** | A database (or service) per tenant | Enforced by infrastructure |
| **Bridge** | Pool for most data, silo for some tenants or some data | Both, chosen per resource |

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| Odoo multi-company | `company_id` on records + record rules + allowed companies in the session | Mature for one group of companies; one database |
| django-tenants | A PostgreSQL schema per tenant, chosen per request | Strong isolation; one schema per tenant to migrate |
| PostgreSQL row-level security | Policies in the database read a session setting | Isolation below the application; one engine, identity passed as a setting |
| Filter in each query | The developer adds `WHERE tenant_id = …` | Leaks on the first forgotten query |

## How Sincpro does it, and why

- **Opt-in and decoupled.** `Tenancy()` is a component. Any entity with a tenant field works:
  `tenancy.discriminator(Invoice)` says which field partitions it; `TenantOwnedMixin` is only a
  recipe that declares `tenant_id`.
- **Isolated by default.** `tenancy.on(billing)` applies a data filter to every execution: reads are
  narrowed to the call's tenants, new records are stamped, writes outside them are not found. A use
  case that declares nothing runs with `WhenUndeclared.ISOLATE` (the default); `WARN` and `IGNORE`
  exist for a service adopting tenancy step by step. What a use case declares, or a block it opens,
  always wins.
- **Each placement is configuration.** Pool uses discriminators; silo and bridge use
  `tenancy.per_tenant(build)`, a resource per tenant (its database, its Odoo, its client) routed by
  the tenant in play. Features do not change.
- **Who may select a tenant is a port.** `Memberships` answers the tenants a subject may select;
  `IdentityMemberships` reads them from the verified token. Sending a tenant id never authorizes
  by itself.
- **Inspectable.** `tenancy.describe()` lists each bus, use case and partitioned aggregate, and
  `tenancy.find_problems()` names what is left undecided.

```mermaid
flowchart LR
    Call["call: identity + tenant"] --> Resolve["TenantIdentifier<br/>header · host · subdomain · deployment"]
    Resolve --> Members["Memberships: may this subject select it?"]
    Members --> Filter["TenantFilter on the execution"]
    Filter --> Pool["pool: WHERE tenant_id IN (...)"]
    Filter --> Silo["silo / bridge: per_tenant resource"]
```

<a id="tenant-access"></a>

## Compose the boundary

1. Resolve the identity at the entrypoint and configure tenant resolution and memberships.
2. Declare how operations behave with a missing tenant, a selection of multiple tenants or
   an explicit cross-tenant call. Treat elevated support access as a distinct policy.
3. Configure entity discriminators and repository filtering for the data the context owns.
4. Select tenant-specific resources when a deployment uses a database or provider per tenant.
   Shared-storage, silo and hybrid placements use different infrastructure choices.

Apply the same effective scope to reads, counts, grouped summaries, lookups, references and
writes. A per-tenant settings value does not filter data by itself. A consumer cannot be
authorized simply by transmitting a tenant ID.

## Executable example

Two companies share the invoices of one service. Ana works in both, Bob in one.

```python
from dataclasses import dataclass

import pytest

from sincpro_framework import DataTransferObject, Feature, BoundedContext
from sincpro_framework.context import EntrypointKind
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import Entity
from sincpro_framework.plugins.tenancy import (
    GetTenantContext,
    JoinTenant,
    ResponseMembership,
    ResponseTenantContext,
    Tenancy,
    TenantNotAllowed,
    TenantOwnedMixin,
    TenantUseCases,
)
from sincpro_framework.plugins.tenancy.adapters.memory import (
    InMemoryMemberships,
    InMemoryTenantCatalog,
)


@dataclass
class Invoice(TenantOwnedMixin, Entity):
    total: int = 0


class CommandIssueInvoice(DataTransferObject):
    total: int


class ResponseInvoice(DataTransferObject):
    id: str
    tenant: str


class QueryInvoiceTotal(DataTransferObject):
    pass


class ResponseInvoiceTotal(DataTransferObject):
    total: int


tenancy = Tenancy(
    memberships=InMemoryMemberships({"ana": ["acme", "globex"], "bob": ["acme"]}),
    catalog=InMemoryTenantCatalog.of("acme", "globex"),
)
billing = BoundedContext("billing", log_after_execution=False)
billing.add_dependency("repository", MemoryRepository())
tenancy.on(billing)


@billing.feature(CommandIssueInvoice)
class IssueInvoice(Feature):
    repository: MemoryRepository

    def execute(self, dto: CommandIssueInvoice) -> ResponseInvoice:
        invoice = Invoice(total=dto.total)
        self.repository.save(invoice)
        return ResponseInvoice(id=invoice.id, tenant=invoice.tenant_id)


@billing.feature(QueryInvoiceTotal)
class InvoiceTotal(Feature):
    repository: MemoryRepository

    def execute(self, dto: QueryInvoiceTotal) -> ResponseInvoiceTotal:
        return ResponseInvoiceTotal(
            total=sum(one.total for one in self.repository.fetch_all(Invoice))
        )


@billing.feature([GetTenantContext, JoinTenant])
@tenancy.without_tenant(reason="who belongs to each company")
class Companies(TenantUseCases):
    pass
```

No use case names a tenant: the record is stamped with the one of the call, and the total is its
own.

```python
def called_by(user: str, tenant: str):
    """A call that came through an entrance: what it names is judged."""
    return billing.context({"user_id": user, "tenant_id": tenant}, kind=EntrypointKind.REST)


with called_by("ana", "acme"):
    assert billing(CommandIssueInvoice(total=100), ResponseInvoice).tenant == "acme"
with called_by("ana", "globex"):
    billing(CommandIssueInvoice(total=7), ResponseInvoice)
    assert billing(QueryInvoiceTotal(), ResponseInvoiceTotal).total == 7
with called_by("bob", "acme"):
    assert billing(QueryInvoiceTotal(), ResponseInvoiceTotal).total == 100
```

A company the caller does not belong to is refused before the use case runs, until somebody lets
them in.

```python
with called_by("bob", "globex"), pytest.raises(TenantNotAllowed):
    billing(QueryInvoiceTotal(), ResponseInvoiceTotal)

billing(JoinTenant(subject="bob", tenant="globex", role="seller"), ResponseMembership)
with called_by("bob", "globex"):
    assert billing(QueryInvoiceTotal(), ResponseInvoiceTotal).total == 7
    assert billing(GetTenantContext(), ResponseTenantContext).allowed == ["acme", "globex"]
```

Code that decides by itself enters the tenant it names, and `describe` says what each use case gets.

```python
with tenancy.with_tenant("acme"):
    assert billing(QueryInvoiceTotal(), ResponseInvoiceTotal).total == 100

described = tenancy.describe()
assert described.use_cases["billing.QueryInvoiceTotal"] == "undeclared: isolated by the bus"
assert tenancy.find_problems() == []
```

## Verify isolation

Test two tenants and an identity with access to both. Exercise selection, cross-tenant denial,
missing context, lookups by known ID, filters, and mutation of an existing row. Test your
explicit exceptions for background and support operations. Check cache keys and application
state such as drafts and interactions for the same scope.

[Tenancy implementation](../../../sincpro_framework/plugins/tenancy/) ·
[Tenancy tests](../../../tests/plugins/tenancy/) · [Repository data policy](../../core/persistence/access.md)

## Tenant resolution

The code first, then what the call names — its context, then the identifiers in order —, then what
the caller chose before, then the credential's own tenant. [Which one fits your case, and
why](choosing.md#which-tenant-a-call-works-in). What a call can name a tenant with:

| Who | How |
|---|---|
| a frontend | its tenant selector writes `tenant_id` (or `tenant_ids`) in the `sincpro-context` header it sends back — what `to_client()` gave it |
| a service | `baggage: tenant_id=acme`, or the whole context through `remote_execution` |
| a token | the identity's tenant (`ClaimMapping(tenant="org_id")`): the only one its calls work in, or where they start with `identity_tenant=IdentityTenant.DEFAULT`; `Tenancy(memberships=IdentityMemberships())` makes the token the only word — a token of no tenant names none |
| a queue | the producer's context in the message's headers; an event names its own tenant — a caller's word, or the producer's with `QueueOptions(trust_context=True)` |
| the code | `with self.tenancy.with_tenant(t):`, `billing.context({"tenant_id": t})`, a cron's run per tenant |
| a header | `ByHeader("x-tenant-id")` — a mobile app, a script, a partner's integration |
| a domain | `BySubdomain("app.example.com")`, `ByHost(r"(?P<tenant>…)\.example\.com")` — any case; a pattern without the `tenant` group is refused when built |
| the deployment | `ByDeployment()` — `TENANT`, or `tenant` in `OTEL_RESOURCE_ATTRIBUTES` |
| anything else | a `TenantIdentifier` of the project's own: `identify() -> str \| None` |

Identifiers read `security.credentials` — what arrived with the call, on every wire (REST,
JSON-RPC, gRPC, MCP, a queue, the remote bus), whether or not anything guards the bus.
What a caller sends — the context or a header — is validated against its memberships; what the
code says and the deployment's tenant are decisions, not claims. With no memberships, a caller's
tenant is taken as it came, and the log says so once. A request that names its tenant for nobody
— a sign-in, a public page on the tenant's subdomain — is in that tenant when the catalog serves
it, and auth decides what it may do there; with no catalog to judge it, it is refused as a tenant
named in the context is. A host the catalog does not hold (`www`) names none, and the next
identifier is asked; a header naming one it does not hold is refused — a typo never lands in
another tenant. An identifier of the project's own says which it is with `ignores_unknown`.

## Switching tenant

| What changes | How | Until |
|---|---|---|
| a block of code | `with self.tenancy.with_tenant(t):` | the block ends |
| one call, named by the caller | `tenant_id` in its context, a header, or `with_tenant(dto.company, validated=True)` | the call ends |
| the caller's session | `self.tenancy.switch_session(t)`, or the built-in `SwitchTenant` | it is switched again |

The session is the one to switch when the choice must outlive the call and the client cannot be
asked to send it. `Tenancy(sessions=issuer)` moves the sessions of a `TokenIssuer`;
`Tenancy(active_tenants=KeyValueActiveTenants())` stores the choice for sessions somebody else
issues, Keycloak or Entra. The use case is the same:

```text
tenancy = Tenancy(memberships=memberships, catalog=catalog, sessions=issuer)

@accounts.feature([GetTenantContext, SwitchTenant])
@tenancy.without_tenant(reason="a person choosing the company to work in")
@auth.authenticated
class MyTenants(TenantUseCases): ...

accounts(GetTenantContext())                 # active, and allowed: what to choose from
accounts(SwitchTenant(tenant="globex"))      # from the next call on, with the same token
```

`without_tenant` lets a caller whose company was suspended choose another; any other use case
refuses them. The call that switches ends in the tenant it began.

**A tenant is whatever has its own data and credential.** When a person holds two systems of one
company, each with its own address and key, each system is a tenant: its address in `placement`,
its options in `settings`, its company as `parent`. `per_tenant` then answers the client of the
active one, and a credential rotated in the catalog is used from the next call:

```text
accounts.add_dependency("odoo", tenancy.per_tenant(odoo_of).routed())    # self.odoo
```

[What a session holds, and the tenant it works in](accounts.md#what-a-session-holds-and-the-tenant-it-works-in)

## Testing

```text
with billing.context({"user_id": "ana", "tenant_id": "acme"}, kind=EntrypointKind.REST):
    billing(QueryListInvoices())                  # validated as a request would be

with tenancy.with_tenant("acme"), tenancy.isolated():
    repository.save(Invoice(...))                 # arranging data of one tenant
```

`billing.context(...)` in a test is the code speaking: pass `kind=EntrypointKind.REST` to play a
caller. A project's own `Memberships` or `TenantCatalog` proves itself by inheriting
`MembershipsContract` / `TenantCatalogContract` (`sincpro_framework.test_environment.unit`). One line
keeps the wiring honest as the service grows: `assert tenancy.find_problems() == []`.

A bounded context proves it never answers one tenant what another holds by inheriting
`TenantIsolationContract`:

```text
class TestBillingIsolation(TenantIsolationContract):
    def make_bounded_context(self) -> BoundedContext:
        return build_billing(MemoryRepository())          # new for each test

    def seed(self, billing: BoundedContext, tenant: str) -> list[str]:
        issued = billing(CommandIssueInvoice(total=100), ResponseInvoice)
        return [issued.id, issued.number]                 # the text that names each record
```

It seeds both tenants (`tenants = ("acme", "globex")`) and runs every read of the bus as each —
the ones built with no argument, an `Export` as JSON Lines with its rows read; `reads` adds the
rest —, failing on the read that answered the other's records. It runs every `Get` and `GetMany` naming each record of the other — `reads_of`
adds the project's reads by identity — and fails unless the read answers as it answers for a
record nobody holds: "not yours" tells the caller the record exists. A read declared across
tenants is left out, as it declared; and when no read answers a tenant its own records, it says
so rather than pass. As new reads are added to the bus, they are run too.

### Reproduce an isolation check

With the repository's test dependencies installed, run
`pytest -q tests/plugins/tenancy/test_tenancy_isolation_contract.py`. Its Billing fixture uses
`TenantOwnedMixin` on the invoice and the same bus for both tenants. Follow the seeded
invoice from the first tenant into a list, export and ID lookup by the second tenant.
The contract also exercises a deliberately unfiltered read to prove it detects the leak.
[Complete Billing fixture and assertions](../../../tests/plugins/tenancy/test_tenancy_isolation_contract.py)

## Reference

`Tenancy`, the ports and the use cases are in `sincpro_framework.plugins.tenancy`. What the framework
ships behind the ports is in `plugins.tenancy.adapters`, each in its file: `memory`, `database_stores`,
`identification`, `identity`, `grants`, `cached`, `active_tenants` and `support`. Every name is in
[public names](../../public-names.md).

### What `Tenancy(...)` takes

| Option | Default | What it decides |
|---|---|---|
| `memberships` | none | The tenants a subject may name. With none, a caller's tenant is taken as it came |
| `catalog` | none | The tenants that exist and are served: status, company, placement, settings |
| `identifiers` | `()` | Where the tenant comes from when the context names none, in order |
| `cross_tenant` | none | Who may work in any tenant: a function, usually `lambda: auth.allows(...)` |
| `hierarchy` | `False` | Whether the branches of a company are selected with it |
| `shared` | `Shared.NEVER` | Whether a record with no tenant is everybody's: `WHEN_EMPTY`, `READ_ONLY_WHEN_EMPTY` |
| `support` | none | `SupportAccesses(store)`: somebody of the platform let in for a reason, for a while |
| `sessions`, `active_tenants` | none | Where the tenant a person chose is remembered: the session of a `TokenIssuer`, or a store |
| `identity_tenant` | `IdentityTenant.FIXED` | Whether the tenant of a credential is the only one its calls work in, or where they start (`DEFAULT`) |
| `publisher` | none | Where `TenantAdded`, `TenantStatusChanged`, `TenantEnteredAcross`, `SupportAccessOpened` and `SupportAccessClosed` are told |

### What a use case or a block says

A decorator is for the whole use case; the same name with `with self.tenancy.…:` is for a block.

| Door | What it does |
|---|---|
| `isolated`, `isolated(when_missing=…)` | Reads narrowed, new records stamped, writes outside not found. With no tenant: `WhenMissing.RAISE`, `SKIP` or `SHARED` |
| `required` | Runs only with a tenant in play; filters nothing |
| `without_tenant(reason)` | Across tenants, by name and in the log |
| `with_tenant(tenant)`, `with_tenants(tenants)` | A block in the tenants the code names; `validated=True` judges them as the caller's word |
| `each_tenant`, `each(run)` | Once for each tenant of the catalog, `concurrency` at a time |
| `criteria(Invoice, criteria)`, `repository(repository)` | The same isolation for one read, or for one repository |
| `per_tenant(build)`, `settings(Shape)`, `migrations(migrations_of)` | A resource, the settings and the migrations of each tenant |

### The use cases that are ready

`TenantUseCases` answers them; a project registers the ones it wants and guards them as any other.

| DTO | What it does | Answers |
|---|---|---|
| `GetTenantContext` | Where the caller works and what they may choose | `ResponseTenantContext` |
| `SwitchTenant` | Moves the session of the caller to another tenant | `ResponseTenantSwitched` |
| `ListTenants`, `PutTenant` | The tenants in one status; one added, or changed in what is named | `ResponseTenants`, `ResponseTenant` |
| `ListTenantMembers`, `JoinTenant`, `LeaveTenant` | Who belongs to a tenant, and with which role | `ResponseTenantMembers`, `ResponseMembership` |
| `OpenSupportAccess`, `CloseSupportAccess` | The caller let into a tenant for a reason, until it ends | `ResponseSupportAccess` |

### Errors

| Error | HTTP | When |
|---|---|---|
| `TenantRequired` | 422 | The call names no tenant and what it does needs one |
| `TenantNotAllowed` | 403 | The caller names a tenant that is not theirs, or that is not served |

## What it does not do

- It authenticates nobody: who the caller is, and whether they may run an operation, is
  [the access control's](README.md).
- It creates no database, schema or service for a tenant: `per_tenant` gives the project the tenant and
  the project answers its resource.
- SQL that a project writes by hand is filtered only by what it adds: `tenancy.criteria(...)`, or its
  own condition.
