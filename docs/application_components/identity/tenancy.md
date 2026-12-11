# Tenancy

Tenancy defines which tenant operates in a call, which tenants the identity is allowed to
select, and how records and dependencies are scoped to that selection. A selected company
is execution data. The tenancy policy gives that data meaning for authorization and reads
or writes.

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

## Verify isolation

Test two tenants and an identity with access to both. Exercise selection, cross-tenant denial,
missing context, lookups by known ID, filters, and mutation of an existing row. Test your
explicit exceptions for background and support operations. Check cache keys and application
state such as drafts and interactions for the same scope.

[Tenancy implementation](../../../sincpro_framework/tenancy/) ·
[Tenancy tests](../../../tests/tenancy/) · [Repository data policy](../../core/persistence/access.md)

## Proposed work

The current isolation checks above exercise the application and repository policies. The proposal would add a PostgreSQL row-level policy underneath those checks for deployments that use shared tables. [Issue #345](https://github.com/Sincpro-SRL/sincpro_framework/issues/345)

## Tenant resolution

First what the context already names, then the identifiers in order:

| Who | How |
|||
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

### Reproduce an isolation check

With the repository's test dependencies installed, run
`pytest -q tests/tenancy/test_tenancy_isolation_contract.py`. Its Billing fixture uses
`TenantOwnedMixin` on the invoice and the same bus for both tenants. Follow the seeded
invoice from the first tenant into a list, export and ID lookup by the second tenant.
The contract also exercises a deliberately unfiltered read to prove it detects the leak.
[Complete Billing fixture and assertions](../../../tests/tenancy/test_tenancy_isolation_contract.py)
