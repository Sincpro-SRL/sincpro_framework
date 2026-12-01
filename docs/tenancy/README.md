# Multi-tenancy — tenant resolution, isolation and placement

`sincpro_framework.tenancy` serves many tenants — customers, companies, organizations — from one
service: which tenant a call works in, who may name it, what each use case reads and writes, and
where each tenant's data lives. It is opt-in and stands alone: a bus without it reads `tenant_id`
from its context as always, and a project with a multi-tenancy of its own goes on using it.

Everything it does is reachable two ways, and both are first-class: **declared** on a use case (a
decorator, or what the bus does with the ones that declare nothing), or **by hand** through
`self.tenancy`, the dependency it injects — switching tenant, crossing, isolating one read, running
per tenant. The built-in use cases are optional; the ports do the same by hand.

## Step by step

Each step works on its own; the next adds an option, never another API.

```python
# 1 — what is partitioned, and the bus. The tenant comes from the context (a token, a frontend).
tenancy = Tenancy()
tenancy.discriminator(Invoice)                       # or TenantOwnedMixin on the entity
tenancy.on(billing)

# 2 — who may name which tenant, and which tenants exist and are served
tenancy = Tenancy(memberships=memberships, catalog=catalog)

# 3 — where the tenant comes from when the context names none
tenancy = Tenancy(memberships=..., catalog=..., identifiers=[ByHeader(), BySubdomain("app.sincpro.com")])

# 4 — what a use case that declares nothing gets: isolated (the default), watched or left alone
tenancy.on(billing, when_undeclared=WhenUndeclared.WARN)

# 5 — a database per customer, a company and its branches, settings per tenant
repositories = tenancy.per_tenant(repository_of)
tenancy = Tenancy(catalog=catalog, hierarchy=True)

# 6 — your own: a TenantIdentifier, Memberships, a TenantCatalog — each a port
```

## Configuration, in one place

| Where | Option | What it decides | Default |
|---|---|---|---|
| `Tenancy(...)` | `memberships=` | which tenants each caller may name — a store of them, or the verified token (`IdentityMemberships()`) | nothing validates a caller's tenant — logged once |
| | `catalog=` | which tenants exist, and which are served (`ACTIVE`) | every tenant named is served |
| | `identifiers=` | where the tenant comes from when the context names none, in order | none |
| | `cross_tenant=` | who may work in any tenant — auth's answer | nobody |
| | `support=` | the support accesses that let a caller into one tenant for a reason, until each ends — `SupportAccesses(store)` | none |
| | `sessions=` | where a member who leaves a tenant is signed out of it — auth's `TokenIssuer` | its sessions live on until they end |
| | `hierarchy=` | a company's branches selected with it | off |
| | `shared=` | whether an empty tenant is everyone's, for what is declared without saying | `Shared.NEVER` |
| | `publisher=` | where what happened to a tenant is told — added, its status changed, entered by support | nothing is told |
| `tenancy.on(bus, ...)` | `when_undeclared=` | what a use case that declares nothing gets | `WhenUndeclared.ISOLATE` |
| `tenancy.discriminator(X, ...)` | `field=`, `shared=`, `criteria=` | the field that partitions `X`, whether empty is everyone's — written by every tenant (`WHEN_EMPTY`) or by none (`READ_ONLY_WHEN_EMPTY`) —, a rule of your own | `tenant_id`, `Shared.NEVER` |
| | `read_by_branches=` | a company's records read in the branches under it, written only by it | off |
| | `mutable=` | a stored record may change tenant inside an isolation selecting both | off — it moves only across tenants |
| | `refers_across=` | the fields that may name another tenant's record — an inter-company link | none: every `EntityID[X]` of a partitioned `X` names a record its tenant reaches |
| `tenancy.shared(X)` | — | `X` is read by every tenant, though it, or a class it inherits, holds a tenant field | — |
| `@tenancy.isolated(...)` | `when_missing=` | what an isolated use case does with no tenant | `WhenMissing.RAISE` |
| `@tenancy.each_tenant(...)` · `each(...)` | `concurrency=`, `status=` | how many tenants at once, which tenants of the catalog | `1`, `ACTIVE` |
| `with_tenant(t, ...)` · `with_tenants(...)` | `branches=`, `status=`, `validated=` | the subtree too, a tenant being set up or taken down, a tenant read from the request judged as the caller's word | exact, `ACTIVE`, the code's decision |
| `tenancy.per_tenant(build, ...)` | `max_tenants=`, `close=`, `kind=` | how many resources are held, how one is let go, the class it answers | `256` |
| `QueueOptions(...)` | `trust_context=` | whether what a message nobody signed carries is the producer's word | a caller's word |
| `CachedMemberships(port, ...)` · `CachedTenantCatalog(port, ...)` | `ttl=`, `cache=` | how long what another system writes behind the port may wait, where the entries are held — this process, or a store every replica shares | `30 s`, this process |
| `DatabaseNumbering(...)` · `MemoryNumbering(...)` | `owned_by=` | the context keys that own a series — `[ContextKey.TENANT_ID]` | one series for everybody |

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

## Tenancy models — pool, silo, bridge

| Mode | What it is | How |
|---|---|---|
| **pool** | every tenant in the same tables, told apart by a field | isolation over a declared discriminator |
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
    issue_invoice.py   @billing.feature(CommandIssueInvoice) — declared, or self.tenancy by hand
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
tenancy.on(billing, when_undeclared=WhenUndeclared.ISOLATE)
```

`tenancy.on(bus)` injects `self.tenancy`; declaring `tenancy: Tenancy` in the dependency context
types it. A hook, an interceptor or an adapter reads the tenant with `use_context()` and inherits
the isolation of the use case it runs in.

One `Tenancy` per bounded context, each declaring its own aggregates, or one the service's
contexts share — both hold. A use case of one context called inside another's execution inherits
the caller's decision, and the isolation learns what the callee's context partitions: billing's
isolated use case asking inventory for stock reads only the tenant's stock, whatever inventory's
bus does with what declares nothing.

## Tenant resolution

First what the context already names, then the identifiers in order:

| Who | How |
|---|---|
| a frontend | its tenant selector writes `tenant_id` (or `tenant_ids`) in the `sincpro-context` header it sends back — what `to_client()` gave it |
| a service | `baggage: tenant_id=acme`, or the whole context through `remote_execution` |
| a token | auth binds the identity's tenant (`ClaimMapping(tenant="org_id")`) and refuses another named for it; `Tenancy(memberships=IdentityMemberships())` makes the token the only word — a token of no tenant names none |
| a queue | the producer's context in the message's headers; an event names its own tenant — a caller's word, or the producer's with `QueueOptions(trust_context=True)` |
| the code | `with self.tenancy.with_tenant(t):`, `bus.context({"tenant_id": t})`, a cron's run per tenant |
| a header | `ByHeader("x-tenant-id")` — a mobile app, a script, a partner's integration |
| a domain | `BySubdomain("app.sincpro.com")`, `ByHost(r"(?P<tenant>…)\.example\.com")` — any case; a pattern without the `tenant` group is refused when built |
| the deployment | `ByDeployment()` — `TENANT`, or `tenant` in `OTEL_RESOURCE_ATTRIBUTES` |
| anything else | a `TenantIdentifier` of the project's own: `identify() -> str \| None` |

Identifiers read `security.credentials` — what arrived with the call, on every wire (REST,
FastAPI, JSON-RPC, gRPC, MCP, a queue, the remote bus), whether or not anything guards the bus.
What a caller sends — the context or a header — is validated against its memberships; what the
code says and the deployment's tenant are decisions, not claims. With no memberships, a caller's
tenant is taken as it came, and the log says so once. A request that names its tenant for nobody
— a sign-in, a public page on the tenant's subdomain — is in that tenant when the catalog serves
it, and auth decides what it may do there; with no catalog to judge it, it is refused as a tenant
named in the context is. A host the catalog does not hold (`www`) names none, and the next
identifier is asked; a header naming one it does not hold is refused — a typo never lands in
another tenant. An identifier of the project's own says which it is with `ignores_unknown`.

## Isolation — declared or by hand

Every behaviour is **one use case** in `tenancy/services`. A decorator declares it for a whole
use case of the bus; `self.tenancy` reaches it from a handler, for a block or one call — the same
code behind each door, so both answer the same way.

| Use case | What it does | Declared | By hand, with `self.tenancy` |
|---|---|---|---|
| **isolation** | reads narrowed to the selected tenants, new records stamped with the active one, a write outside *not found* | `@tenancy.isolated` | `with self.tenancy.isolated():` · `self.tenancy.repository(repo)` · `self.tenancy.criteria(X, c)` |
| **a tenant required** | refused before it runs without an active tenant; nothing filtered | `@tenancy.required` | `with self.tenancy.required():` |
| **crossing tenants** | the isolation off, by name, logged | `@tenancy.without_tenant(reason=...)` | `with self.tenancy.without_tenant(reason=...):` |
| **switching tenant** | another tenant, a sub-selection, its branches, one being set up; a tenant read from the request judged first | — | `with self.tenancy.with_tenant(t):` · `with_tenants([...], branches=True)` · `with_tenant(t, status=...)` · `with_tenant(dto.company, validated=True)` |
| **every tenant** | once per tenant of the catalog — the active ones, or those in a `status` — each in its own; several at once each in a transaction of its own; a failure never stops the others, a `ProgrammingError` stops what has not started | `@tenancy.each_tenant(concurrency=N, status=...)` | `self.tenancy.each(run, tenants=[...], concurrency=N, status=...)` |
| **a resource per tenant** | the active tenant's database, Odoo, client | — | `tenancy.per_tenant(build).current` · `.of(t)` · `.routed()` |
| **the tenant's settings** | how the active tenant is configured, typed — `TenantRequired` with no active tenant | — | `self.tenancy.settings(Shape, section)` |
| **who may** | asked without raising | — | `allows(t)` · `allowed` · `active` · `selected` · `tenant()` |
| **the catalog and memberships** | add, suspend, offboard a tenant; join and leave | the built-in use cases | `self.tenancy.catalog.put(...)` · `self.tenancy.memberships.join(...)` |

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

class OverdueInvoices(Feature):                          # by hand: one block isolated
    def execute(self, dto):
        rates = self.repository.fetch_all(ExchangeRate)      # not partitioned
        with self.tenancy.isolated():                        # the tenant's only
            return self.repository.fetch_all(Invoice, overdue)

class InvoiceTotals(Feature):                            # by hand: the condition in sight
    def execute(self, dto):
        criteria = self.tenancy.criteria(Invoice, dto.criteria)
        return self.repository.measures(Invoice, criteria, total=("sum", "total"))

class CloseBranches(Feature):                            # by hand: the tenants this data names
    def execute(self, dto):
        for company in dto.companies:
            with self.tenancy.with_tenant(company), self.tenancy.isolated():
                self.repository.save(Closing(day=dto.day))

@tenancy.without_tenant(reason="consolidated report")       # auth decides who may
class ConsolidatedReport(ApplicationService): ...
```

## Undeclared use cases — `when_undeclared`

The bus says it once, where tenancy is put on it — and what a use case declares, or a block it
opens by hand, always wins:

| `when_undeclared` | A use case that declares nothing, called alone |
|---|---|
| `ISOLATE` (default) | isolated: reads narrowed, new records stamped. With no tenant it runs until it touches something partitioned — a public list of currencies runs, reading invoices is `TenantRequired` |
| `WARN` | runs as written; reading or creating something partitioned without deciding — no isolation, no crossing, no condition written by hand — is logged once per use case and aggregate |
| `IGNORE` | runs as written, nothing said |

Called inside another use case, a use case that declares nothing inherits what its caller
decided. `ISOLATE` is the default: what a person or an agent forgets to declare stays inside its
tenant — it fails closed. `WARN` finds what a service adopting tenancy has left undecided;
`IGNORE` is for a service that decides by hand everywhere.

## Cross-tenant access

Cross-tenant access is a declaration you can find, never a habit:

- **An entity added later is read by every tenant until it is declared** — nothing is partitioned
  by convention. One that holds a field named as a discriminator (`tenant_id`, or the field a
  declared one uses) and was never declared is logged once when an isolated execution reads it:
  `tenancy.discriminator(X)` partitions it, `tenancy.shared(X)` says every tenant reads it.
- **A use case that reads across tenants says why** — `@tenancy.without_tenant(reason=...)`, or
  the block by hand; each crossing is logged with its reason and who crossed, and auth decides
  who may run it.
- **A use case that decides by hand is not stepping out** — `self.tenancy.criteria(...)`,
  `self.tenancy.repository(...)`, `with self.tenancy.isolated():` are decisions; nothing warns
  about them.

What to avoid is stepping out everywhere: a bus whose use cases mostly cross tenants has no
isolation left. Leave `ISOLATE` on the bus and the few crossings declared, each with its reason.

## Support access — a reason and an expiry

`cross_tenant` lets a caller into every tenant, always. A support agent who helps one customer
opens an access to that tenant, says why, and is let in only until it ends:

```python
tenancy = Tenancy(memberships=..., catalog=..., support=SupportAccesses(RedisKeyValue.from_url(url)))

class CommandOpenSupport(OpenSupportAccess): ...          # tenant, reason, minutes
class CommandCloseSupport(CloseSupportAccess): ...

@accounts.feature([CommandOpenSupport, CommandCloseSupport])
@auth.requires(Platform.SUPPORT)                           # who may open one: auth's to say
class Support(TenantUseCases): ...

self.tenancy.open_support_access("acme", "ticket #4127: the invoice will not print",
                                 lasting=timedelta(minutes=30))     # the same, by hand
```

The caller in play is the one let in — a known caller, with a reason, into a tenant the catalog
serves. Until the access ends or is closed, a call naming that tenant is let in, and each
execution there is recorded: logged, and `TenantEnteredAcross` told with its `reason` and
`until`. `SupportAccessOpened` and `SupportAccessClosed` are told too. Past its end the tenant is
refused again, whatever the store still holds. One lasts at most `longest` — eight hours by
default, `SupportAccesses(store, longest=timedelta(hours=2))` —: a while, never a membership.
`SupportAccesses()` holds them in this process; a store every replica shares holds them for all
of them.

## Offboarding a member — revocation

```python
tenancy = Tenancy(memberships=memberships, sessions=issuer)    # auth's TokenIssuer
tenancy.leave("user:ana", "globex")                            # or the built-in LeaveTenant
```

The membership ends and, with `sessions`, every session of the member working in that tenant is
signed out at once (`TokenIssuer.revoke_subject(subject, tenant="globex")`); its sessions in its
other tenants go on, and switching one back to `globex` is refused — a session switches only to a
tenant its subject belongs to (`refresh(token, tenant=...)`, [accounts](../auth/accounts.md)). The
memberships' port written by hand (`memberships.leave`) signs nobody out.

## Introspection — `describe()` and `find_problems()`

Like auth, tenancy answers what it decides — read off the buses it is on, without building one:

```python
tenancy.describe()
    ->  TenancyDescription(
            buses={"billing": WhenUndeclared.ISOLATE},
            use_cases={"billing.CommandIssueInvoice": "isolated",
                       "billing.QueryConsolidated": "across tenants: consolidated report",
                       "billing.CommandDunning": "once per tenant (4 at a time, active) + isolated",
                       "billing.QueryCurrencies": "undeclared: isolated by the bus"},
            partitioned={"Invoice": "company_id, read by branches"}, shared=["Currency"],
            memberships="DatabaseMemberships", catalog="DatabaseTenantCatalog", ...)

def test_the_tenancy_of_billing_is_wired_as_declared():
    assert tenancy.find_problems() == []
```

`find_problems()` names what would not work as declared: a use case declared that no bus it is on
runs, `without_tenant` beside another declaration (crossing wins, the rest never holds), once per
tenant with no catalog, a discriminator or a `refers_across` naming what the aggregate does not
hold. Every execution's span says what tenancy decided — `sincpro.tenancy`, in the same words —
and the interceptor is `Tenancy.interceptor[billing]` in the build log and in
`introspection.describe(bus, Command)`.

Every wire publishes it beside each operation, the way auth's access is: `x-sincpro-tenancy` on
the OpenAPI operation and the OpenRPC method, `tenancy` on the gateway's manifest, and
`x-sincpro-tenancy` in an MCP tool's `_meta`. A frontend reads whether it must name a tenant, an
agent whether a tool works in one; a bus with no `Tenancy` publishes nothing of it.

```json
"post": {"x-sincpro-dto": "CommandIssueInvoice", "x-sincpro-tenancy": "isolated", ...}
```

## Record ownership — reads, writes and references

The same isolation serves an ERP's companies and a SaaS's customers; what differs is said per
aggregate, where it is declared:

```python
tenancy.discriminator(Invoice)                                         # its tenant's only
tenancy.discriminator(Partner, shared=Shared.WHEN_EMPTY)               # no company: every company's
tenancy.discriminator(Currency, shared=Shared.READ_ONLY_WHEN_EMPTY)    # no tenant: read by all, written by none
tenancy.discriminator(Account, field="company_id", read_by_branches=True)   # a company's, read in its branches
tenancy.discriminator(Vehicle, mutable=True)                           # moved between the companies selected
```

| A record of… | Read by | Written by |
|---|---|---|
| one tenant | the executions that select it | the same — the tenant of a stored record is immutable |
| no tenant, `Shared.WHEN_EMPTY` | every tenant | every tenant — Odoo's `company_id = False`: master data the companies share |
| no tenant, `Shared.READ_ONLY_WHEN_EMPTY` | every tenant | only across tenants (`without_tenant`), or with no tenant named (`WhenMissing.SHARED`) — a platform's catalog |
| a company, `read_by_branches=True` | the company, and every active branch under it | the company — a branch's write is `TenantNotAllowed` |

**The tenant of a stored record is immutable.** Inside an isolation, a record that changes its tenant field
— to another tenant the execution selects, or from no tenant into one — is `TenantNotAllowed`,
whichever door the write takes: a save, `update_all` setting the field, a flush of a plain
session. Moving it is a decision across tenants, written as one —
`with self.tenancy.without_tenant(reason="the truck is sold to globex")` —, or the aggregate says
its records move between the companies a user works in: `mutable=True`. An id of a record of
another tenant is answered as not found, as always: the change is judged only once the record as
stored is the execution's own.

What a read sees and what a write may reach are each the filter's: a write by criteria
(`update_all`, `remove_all`, an upsert) reaches only what the execution may write, so a tenant's
`update_all` never touches a read-only catalog's rows nor its company's from a branch.

**A record points only at what its tenant reaches.** Every `EntityID[X]` a record of a tenant
holds — `customer_id: EntityID[Customer]`, a list of them —, when `X` is partitioned too, names a
record that tenant reads: its own, a shared one, its company's when `X` is `read_by_branches`.
Derived from the type, nothing to declare — Odoo's `check_company`. An id out of reach is an
`InvalidValue` on that field, the same whether the record lives in another tenant or nowhere. It
is judged when the transaction commits, as a deferred foreign key is: an invoice and the customer
it names are saved in either order, in one save or two of one unit of work, and a unit that points
out of reach writes nothing. A stored record is judged on the references it changes, so an old
record that points across tenants still takes an edit of anything else. An inter-company link is
declared where tenancy is configured:

```python
tenancy.discriminator(Purchase, refers_across=["source_sale_id"])   # globex's purchase names acme's sale
```

## Per-tenant resources — silo and bridge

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
that raises is logged, never failing the call). A bridge is a `build` that answers the shared
repository for a pooled tenant and its own for a siloed one — a build may ask for another
tenant's resource, never in a circle. The routed stand-in answers `isinstance` for the class
`build` is annotated to answer (`-> Repository`), or `kind=` for a lambda, so `EntityReads` and
`tenancy.repository(...)` take it; what Python asks of the object itself — a copy, a container's
`__IS_PROVIDER__` — never builds anything.

## Recipes

### A cron per tenant

```python
@billing.app_service(CommandDunning)
@tenancy.each_tenant(concurrency=4)       # once per active company of the catalog
@tenancy.isolated                          # each run sees its company only
class Dunning(ApplicationService):
    def execute(self, dto: CommandDunning) -> None:
        for invoice in self.repository.fetch_all(Invoice, overdue).items:
            self.publisher.publish(InvoiceOverdue(invoice_id=invoice.id))   # as that company's

@cron_billing.cron("0 2 * * *", timezone="America/La_Paz")
class NightlyDunning(Cron):
    def run(self, tick: Tick) -> None:
        self.billing(CommandDunning())     # called once; tenancy runs it per company
```

The cron names no company — it is code, never validated against memberships. A company that
fails never stops the others; the failures are raised together at the end. When the companies to
run are the project's to choose — only those with electronic invoicing — the use case does it by
hand: `self.tenancy.each(run, tenants=[t for t in candidates if invoicing_on(t)])`. The cron
itself may do it, given `tenancy` as a dependency
(`cron_billing.add_dependency("tenancy", tenancy)`):
`self.tenancy.each(lambda: self.billing(CommandDunning()))`.

### An event with its company

```python
@dataclass
class InvoiceIssued(DomainEvent):                 # billing publishes it
    tenant_id: str | None = None
    invoice_id: str = ""

@accounting.feature(InvoiceIssued)                 # accounting hears it — nothing to declare
@tenancy.isolated
class Book(Feature):
    def execute(self, event: InvoiceIssued) -> None:
        ...                                        # in the company the event names
```

The message goes out with the event's company and the producer's context. The consumer judges
it as a caller's word by default: the user it names must be a member of that company, so a
message a cron published — no user — is refused; and with auth on the consumer, a message nobody
signed is an unknown caller's, whose company auth drops before tenancy sees it. A queue only this
system's own services write to says so once, where its gateway is built:

```python
QueueGateway(broker, [accounting], options=QueueOptions(trust_context=True))
```

Then what a message nobody signed carries is the producer's word: the consumer works in the
company the message names, checked only against the catalog — auth on that bus no longer drops it. A
message an identity signed is judged by that identity as any caller's is, trusted queue or not:
auth refuses a tenant that is not the identity's own, and tenancy validates the tenant against
the memberships of the user it acts as — a service identity reaches a tenant through
`cross_tenant` or a membership of its own.

### An inter-company transaction

Acme sells to globex, a company of the same group: confirming the sale creates globex's purchase
in the same unit of work — both or neither. The application layer composes it; the purchase names
the sale it came from, an inter-company link declared once:

```python
tenancy.discriminator(Purchase, refers_across=["source_sale_id"])

@billing.app_service(CommandConfirmSale)
@tenancy.isolated
class ConfirmSale(ApplicationService):
    def execute(self, dto: CommandConfirmSale) -> ResponseConfirmSale:
        with self.repository.context():                          # one unit of work
            sale = self.feature_bus(CommandPostSale(sale_id=dto.sale_id), ResponsePostSale)
            with self.tenancy.with_tenant(sale.buyer_company):    # what the sale names
                self.feature_bus(CommandCreatePurchase(source_sale_id=sale.id), ResponseCreatePurchase)
        return ResponseConfirmSale(sale_id=sale.id)
```

The buyer is the company the stored sale names — the code's decision, entered whether or not the
user is a member of it; a company the caller sent goes through `with_tenant(dto.company,
validated=True)` instead. Every other reference of the purchase still names globex's own records,
and a refusal anywhere undoes the sale too.

### Gapless numbering per tenant

```python
numbering = DatabaseNumbering(database, counters, owned_by=[ContextKey.TENANT_ID])

class IssueInvoice(Feature):
    def execute(self, dto):
        number = self.numbering.next_number("F", scope=dto.branch)   # acme's F-1, globex's F-1
```

Each company numbers on its own, and a `scope` asked for lives inside it. Without `owned_by`
there is one series for everybody — the tenant is written into `scope` by hand if wanted.

### Object storage per tenant

```python
def storage_of(tenant: Tenant) -> ObjectStorage:
    return ObjectStorage(S3CompatibleObjectStore("documents", s3, prefix=f"{tenant.id}/"), secret)

billing.add_dependency("storage", tenancy.per_tenant(storage_of).routed())
```

`self.storage.put(...)` writes under the active company's prefix — or its own bucket, if
`storage_of` says so.

### Provisioning and offboarding a tenant

What happens to a tenant is told to `Tenancy(publisher=...)` — the framework's `Publisher`, or
anything with `publish(event)` —, when the built-in `PutTenant` or `self.tenancy.put_tenant(...)`
writes it:

| Event | When | Carries |
|---|---|---|
| `TenantAdded` (`tenancy.tenant.v1.added`) | a tenant the catalog did not hold is written | `entity_id`, `status`, `parent` |
| `TenantStatusChanged` (`tenancy.tenant.v1.status_changed`) | its status moved — set up, suspended, reactivated, offboarded | `entity_id`, `previous`, `status` |
| `TenantEnteredAcross` (`tenancy.tenant.v1.entered_across`) | a caller worked in tenants it is no member of, let in by `cross_tenant` or a support access | `tenants`, `actor`; `reason`, `until` of the support access |
| `SupportAccessOpened` (`tenancy.support.v1.opened`) | a support access was opened | `entity_id`, `actor`, `reason`, `until` |
| `SupportAccessClosed` (`tenancy.support.v1.closed`) | it was closed before it ended | `entity_id`, `actor` |

Each carries who did it (`actor`) and the flow it belongs to (`correlation_id`); a publisher that
fails never undoes what was written — the event is logged whole. Two puts at once may tell one
change twice: a listener is idempotent. The catalog's port written by hand (`catalog.put`) tells
nobody.

```python
tenancy.put_tenant(Tenant("newco", status=TenantStatus.PROVISIONING, placement={"url": url}))

def billing_migrations_of(tenant: Tenant) -> Migrations:     # one tenant's, on its database
    billing = ContextMigrations("billing", BILLING_STEPS)
    billing.store("main", AlembicEngine(billing_tables, repositories.of(tenant.id).database))
    return Migrations([billing])

tenant_migrations = tenancy.migrations(billing_migrations_of)

@billing.app_service(CommandProvision)
@tenancy.each_tenant(status=TenantStatus.PROVISIONING)
class Provision(ApplicationService):              # every tenant being set up
    def execute(self, dto: CommandProvision) -> None:
        tenant = self.tenancy.active
        migrated = tenant_migrations.upgrade(tenants=[tenant], status=TenantStatus.PROVISIONING)
        if migrated[tenant].failure is not None:
            raise migrated[tenant].failure         # still provisioning: the next run tries again
        seed(self.repository)
        self.tenancy.put_tenant(replace(self.tenancy.tenant(), status=TenantStatus.ACTIVE))

with tenancy.with_tenant("oldco", status=TenantStatus.OFFBOARDED):
    export(repositories.current)                   # a tenant no caller reaches any more
```

A caller never names a tenant that is not served; the code that sets one up or takes it down
names its status. Every active tenant's database is migrated with `tenant_migrations.upgrade()`,
each answering what it applied or why it stopped — one that stops never stops the others —, and
a deploy reaches them through the migrations command line:
`command_line(migrations, tenants=tenant_migrations)` takes `upgrade --every-tenant` and
`status --tenant acme` ([migrations](../migrations/README.md#a-database-per-tenant)).

## Tenant hierarchies — a company and its branches

```python
catalog.put(Tenant("acme"))
catalog.put(Tenant("acme-sur", parent="acme"))
tenancy = Tenancy(memberships=..., catalog=catalog, hierarchy=True)
```

What a caller selects is widened: choosing `acme` selects its active branches with it — reads
see them all, writes go to the active one — and a member of `acme` may select `acme-sur`. Upward,
per aggregate: `tenancy.discriminator(Account, field="company_id", read_by_branches=True)` lets a
branch read its company's chart of accounts, taxes or journals — and the company above it, up to
the first that is not active —, while it writes only its own (Odoo 17's `parent_of`). The
ancestors are asked of the catalog once per execution. A
suspended branch never blocks its company: it is left out, with what hangs from it. What the
code names is exact — a run per tenant (`each`) never processes a branch twice — and asks for
the subtree when it wants it: `with self.tenancy.with_tenant("acme", branches=True):`.

The catalog answers the subtree in one statement (`DatabaseTenantCatalog.descendants`, a
recursive CTE). A suspended company takes its branches out with it. `MembershipRoles(memberships,
catalog)` gives auth the member's roles, a branch adding its company's. A hierarchy is read from
the catalog: `hierarchy=True` without one is refused when `Tenancy` is built.

## Per-tenant settings

```python
class InvoicingSettings(DataTransferObject):
    series: str = "F"
    copies: int = 1

self.tenancy.settings(InvoicingSettings, "invoicing").series   # from Tenant.settings, typed
```

Defaults where the tenant says nothing. Placement and settings are JSON, written as every
message of the framework is: a `Decimal` or a date as its text — the typed read gives it back —,
a secret as the value it holds; every catalog, the one in memory included, hands back the same.
What a tenant is *entitled* to — a plan's features — is auth's (`GrantStore.entitle`); how it is
*configured* is here.

## Per-tenant values — `ByTenant[T]`

A field whose value is each company's own — a product's cost, the account an invoice posts to —
is one record with a `ByTenant[T]` field, stored in one JSON column:

```python
@dataclass
class Product(Entity):
    cost: ByTenant[Decimal] = field(default_factory=ByTenant[Decimal])

product.cost.current              # the tenant in play's — the default where it has none
product.cost.set(Decimal("11"))   # the tenant in play's alone
```

What a use case answers carries the tenant in play's value only — never another company's —, a
form's value sets it alone, and criteria filter and order by it, in memory and in SQL
([a value per tenant](../ddd/by-tenant.md)).

## Roles per tenant — `MembershipRoles`

```python
GrantResolver(grant_catalog, MembershipRoles(tenancy.memberships, tenancy.catalog))
```

Who belongs where, and with which role, is written once — in the memberships — and auth reads
the roles of the tenant the identity acts in. Roles add up down the hierarchy, as role
assignments on a scope do: a company's admin is an admin in every branch, whatever membership it
also holds there.

## Caching the membership and catalog ports

Each request validates its tenant against the memberships and the catalog. A service that asks a
database or an identity provider for them puts a cache in front:

```python
tenancy = Tenancy(
    memberships=CachedMemberships(DatabaseMemberships(...)),
    catalog=CachedTenantCatalog(DatabaseTenantCatalog(...), ttl=timedelta(minutes=1)),
)
CachedMemberships(..., cache=Cache(RedisKeyValue(redis), namespace="billing"))   # every replica
```

What changes through the cached port — the built-in use cases, `put_tenant`, `join`, `leave` —
is forgotten at once: a member who left, or a tenant suspended, is refused on the next request,
by every replica sharing the cache's store; a replica holding an entry in its own process answers
it until it expires. What another system writes behind the port waits for the entry to expire:
`ttl` is how long a revocation may wait. A tenant's members, an administration read, are never
cached. Each is still the port: both pass `MembershipsContract` and `TenantCatalogContract`.

## Guarantees

| Rule | What it means |
|---|---|
| **The nearest declaration wins** | an isolated use case calling one `without_tenant` → that one reads every tenant; a crossing one calling an isolated one → that one is isolated |
| **No declaration inherits, or takes the bus's** | a use case that declares nothing, called inside another, inherits its decision; called alone, it gets `when_undeclared` |
| **By hand is the same use case** | `self.tenancy.isolated()`, `with_tenant`, `without_tenant`, `each` behave as their decorators do |
| **The tenant travels; the isolation does not** | another service, a queue, a consumer of events receives `tenant_id`, validated at its entrance — or trusted, when the queue is said to be the system's own and nobody signed the message; whether it isolates is its own declaration |
| **The caller is judged, the code decides** | a tenant a caller sends — in the context or a header — is validated against its memberships (an anonymous caller names none in the context; the request's own tenant is the catalog's to judge for it); what the code sets is the code's decision |
| **A caller reaches only what is served** | a tenant provisioning, suspended or offboarded is refused to a caller; the code reaches it by naming its `status` |
| **A use case that names its own tenants is never refused for the caller's** | `without_tenant` and `each_tenant` run without a tenant the caller may not use — dropped, logged; a use case that works in it is refused |
| **Validated once per execution, cached never across** | a nested call in the same tenants is not validated again; a member taken out of a tenant, or a tenant suspended, is refused from the next request on; nothing is written before it passed, and outside an execution — a project's own route — it is validated at each read and cached nowhere |
| **What is mine and what is not** | another tenant's record is never found by id — the answer a record that does not exist gets; a record that names another tenant is `TenantNotAllowed` on save, judged by its own field, stored or not |
| **Only a new record is stamped** | editing a shared record inside a tenant never moves it |
| **The tenant of a stored record is immutable** | moved across tenants, or declared `mutable=True`; `update_all` setting the tenant is refused |
| **A tenant read from the request is the caller's word** | `with_tenant(dto.company, validated=True)` judges it as an entrance does; without it, what the code names is the code's decision |
| **A record points only at what its tenant reaches** | every `EntityID[X]` of a partitioned `X`, judged at the commit; an inter-company link is declared (`refers_across`) |
| **Support is recorded** | a caller let into a tenant it is no member of — by `cross_tenant`, or by a support access with its reason and end — is logged and told (`TenantEnteredAcross`) with who it was |
| **Everyone's is written on purpose** | a new record with several tenants selected and none active is `TenantRequired` — an aggregate shared when empty too; a record of no tenant is written across tenants (`without_tenant`) or with `WhenMissing.SHARED` and no tenant named |
| **Every context's declarations hold in one execution** | an isolation carries the discriminators of each bounded context it passes through: what any of them partitions is narrowed, whichever context's use case reads it |
| **Declared, never by convention** | a `tenant_id` nobody declared is a field like any other — warned about once, until `discriminator` or `shared` says which |
| **Threads and tasks inherit it** | `ContextExecutor`, `ContextThread`, `aio` copy the context; a bare `threading.Thread` does not |

## Integration with the rest of the framework

| Piece | With tenancy |
|---|---|
| Repository, `EntityReads`, `Edit`, `Import`, `Export`, a nested Feature, a plain session | read through the isolation the use case asked for ([data filters](../persistence/data-filters.md)); an upsert never takes a key another tenant holds — `text()` is not filtered |
| Tables | `tenant_columns()`, `unique_per_tenant("number")`, `tenant_foreign_key(...)`; `tenant_table`, `membership_table` — Alembic picks them up |
| Domain events | an event base that declares `tenant_id` is stamped and filtered; `event_table(..., *tenant_columns())`; the envelope carries the event's own tenant |
| Queues | the producer's context travels with each message; `QueueOptions(trust_context=True)` takes it as the producer's word |
| Gapless numbers | `owned_by=[ContextKey.TENANT_ID]`: one series per tenant |
| Object storage | a store per tenant with `per_tenant` — a prefix, or a bucket, each |
| External keys | `ExternalKey.scope` is the tenant: two tenants importing the same file never collide |
| Query cache | partitioned by tenant whatever the `QueryCachePolicy` — `owned_by=()` for reference data every tenant shares —, and by caller under auth's record or field rules |
| `bus.cache`, idempotency, drafts | partitioned by tenant and user — `@bus.cache(owned_by=...)` and `drafts(by=...)` name another owner |
| Pipeline runs | partitioned by tenant |
| Rate limits | `RateLimiter("orders", 100, per=timedelta(minutes=1), by="tenant_id")` — one tenant never spends another's |
| Observability | `tenant` on every log, span and error; what tenancy decided on each use case's span (`sincpro.tenancy`); the deployment's tenant on metric series (a request's, as a label you declare); a crossing is logged with its reason |
| Auth | `acting_tenant(identity)` for requirements, roles per tenant, entitlements, outgoing credentials; `cross_tenant` is auth's answer, asked by tenancy; `MembershipRoles` |

## Built-in use cases

Optional — the same is done by hand with `self.tenancy.put_tenant(...)`, `self.tenancy.catalog`
and `self.tenancy.memberships`.

```python
class QueryMyTenants(GetTenantContext): ...
class CommandPutTenant(PutTenant): ...

@accounts.feature([QueryMyTenants, CommandPutTenant])
class Tenants(TenantUseCases): ...
```

`GetTenantContext` (a frontend's tenant selector), `ListTenants`, `PutTenant` (adds a tenant, or
changes what it names: left out or null keeps — whatever a wire sends —, `""` and `{}` clear,
`parent=""` takes a branch out of its company), `ListTenantMembers`, `JoinTenant`, `LeaveTenant`
(the member's sessions there signed out, with `sessions=`), `OpenSupportAccess` /
`CloseSupportAccess` (the caller let into a tenant for a reason, for some minutes).
By hand, a tenant changed is `tenancy.put_tenant(replace(tenancy.catalog.get("acme"), status=TenantStatus.SUSPENDED))` — told to the publisher, as the built-in tells it; `catalog.put` writes it and tells nobody.

## Testing

```python
with billing.context({"user_id": "ana", "tenant_id": "acme"}, kind=EntrypointKind.REST):
    billing(QueryListInvoices())                  # validated as a request would be

with tenancy.with_tenant("acme"), tenancy.isolated():
    repository.save(Invoice(...))                 # arranging data of one tenant
```

`bus.context(...)` in a test is the code speaking: pass `kind=EntrypointKind.REST` to play a
caller. A project's own `Memberships` or `TenantCatalog` proves itself by inheriting
`MembershipsContract` / `TenantCatalogContract` (`sincpro_framework.runtime.testing`). One line
keeps the wiring honest as the service grows: `assert tenancy.find_problems() == []`.

A bus proves it never answers one tenant what another holds by inheriting
`TenantIsolationContract`:

```python
class TestBillingIsolation(TenantIsolationContract):
    def make_bus(self) -> UseFramework:
        return build_billing(MemoryRepository())          # new for each test

    def seed(self, bus: UseFramework, tenant: str) -> list[str]:
        issued = bus(CommandIssueInvoice(total=100), ResponseInvoice)
        return [issued.id, issued.number]                 # the text that names each record
```

It seeds both tenants (`tenants = ("acme", "globex")`) and runs every read of the bus as each —
the ones built with no argument, an `Export` as JSON Lines with its rows read; `reads` adds the
rest —, failing on the read that answered the other's records. It runs every `Get` and `GetMany` naming each record of the other — `reads_of`
adds the project's reads by identity — and fails unless the read answers as it answers for a
record nobody holds: "not yours" tells the caller the record exists. A read declared across
tenants is left out, as it declared; and when no read answers a tenant its own records, it says
so rather than pass. As new reads are added to the bus, they are run too.

## Extending it

- **Ports.** `TenantIdentifier` (`identify`), `Memberships` (`tenants_of`) and `TenantCatalog`
  (`get`, `ids`) are the contract; `join`, `leave`, `put`, `children` are optional. An identity
  provider's organizations, an Odoo's `company_ids`, a control plane — each an adapter. A tenant
  by a path segment, a query parameter or a cookie is an identifier of five lines:
  `security.credentials` holds `uri`, `query` and `cookies`.
- **A rule of the project's own.** `tenancy.discriminator(Project, criteria=lambda tenants: ...)`.
- **Below it.** `TenantFilter` is a `DataFilter`; `DataFilters.applied(...)` applies any filter to
  a block, and a store may hold filters of its own — one may read wider than it lets write
  (`write_criteria`) and hold fields once stored (`immutable`).
- **The token as memberships.** `IdentityMemberships(claim=...)` reads them from the verified
  identity; a `Memberships` of your own reads an identity provider's API the same way.
- **A multi-tenancy of your own.** Use none of this: the context keys stay.

## Mistakes an agent makes

- **Filtering by tenant by hand** with a value of the DTO: forgeable, and the read it forgets
  leaks. Declare the isolation, or write it out with `self.tenancy.criteria(...)`.
- **A `tenant_id` field with no declaration**, expecting it filtered. Nothing is by convention:
  `tenancy.discriminator(Invoice)` or `TenantOwnedMixin` — the log names the ones left undeclared.
- **`with_tenant` alone, expecting a filtered read.** It switches the tenant; reads are narrowed
  by isolation — declared, the bus's `ISOLATE`, or `with self.tenancy.isolated():`.
- **`with_tenant(dto.company)` with a company the caller sent.** That is the caller's word:
  `with_tenant(dto.company, validated=True)` — otherwise a member of one company opens another's.
- **Moving a record by setting its tenant field.** Refused inside an isolation; a move is a
  crossing with its reason, or the aggregate is declared `mutable=True`.
- **A platform's catalog declared `Shared.WHEN_EMPTY`.** Every tenant may then change it:
  `Shared.READ_ONLY_WHEN_EMPTY` is read by all and written by none.
- **An inter-company link left undeclared.** Globex's purchase naming acme's sale is refused as a
  reference out of reach: `tenancy.discriminator(Purchase, refers_across=["source_sale_id"])`.
- **`catalog.put` by hand, expecting a provisioning to start.** The port tells nobody:
  `self.tenancy.put_tenant(...)`, or the built-in `PutTenant`.
- **`without_tenant` to "fix" a `TenantRequired`.** It reads every tenant; name the tenant, or use
  `when_missing=WhenMissing.SHARED` for what is public.
- **Stepping out everywhere.** A crossing per use case is a bus with no isolation; `ISOLATE` with a
  few declared crossings, each with its reason.
- **Building a client per call** for a tenant's Odoo or database: `tenancy.per_tenant(build)`
  holds one per tenant and lets it go.
- **A cache of memberships written by hand** — a dict, an `lru_cache`: nothing forgets a member
  who left. `CachedMemberships` / `CachedTenantCatalog` forget what changes through them.
- **One numbering for every company.** `owned_by=[ContextKey.TENANT_ID]` on the store.
- **`@tenancy.each_tenant` on a use case that answers something.** It answers nothing; an answer
  per tenant is `self.tenancy.each(run)`.
- **`each(run, concurrency=8)` inside an open `repository.context()`.** Concurrent tenants run on
  threads, each in a transaction of its own, outside the caller's — they never share its session,
  and they wait for what it locked. One at a time (the default) stays inside it.
- **A bare `threading.Thread` inside an isolated use case.** It starts with no context, so with no
  isolation: `ContextExecutor` / `ContextThread`.
- **Expecting another service to be isolated because this one is.** The tenant travels; each bus
  declares its own isolation.

## Design rationale

- **Isolation is not authorization.** Auth says who may run a use case; tenancy which rows it
  touches. `cross_tenant` and `MembershipRoles` are where they meet.
- **The use case decides, the framework executes.** The database holds no tenant rule;
  SQLAlchemy applies the isolation a use case asked for to every statement it runs
  (`with_loader_criteria`, manifesto §25) — nested calls and plain sessions included.
- **By hand and declared are one thing.** A decorator, a block and `self.tenancy` never
  disagree, because they are the same code; an ERP decides much of its tenancy by hand.
- **Chosen where it is configured.** What a bus does with what nobody declared, whether a queue
  is trusted, whether numbers are per tenant — each one option, in sight.
- **Refused, never widened.** No tenant named is `TenantRequired`; reading across tenants is asked
  by name and logged.

Not yet: Postgres row-level security as a second line (#345).
