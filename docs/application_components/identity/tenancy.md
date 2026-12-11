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
