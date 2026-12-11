# Row scope, fields and archive lifecycle

The application decides which inputs and records an identity may access. The repository can
apply data restrictions to reads and writes. A UI control, a client filter or a gateway's
catalog alone cannot enforce record access.

## Why a list filter alone is insufficient

A list can correctly show only one company’s invoices while a detail lookup still returns any
invoice whose ID is known. Apply the effective scope to every read path, including counts and
grouped totals that disclose information without returning individual rows. Exercise the same
identity through each supported operation.

| Concern | Where to enforce |
|---|---|
| Permission to invoke an operation | The handler's authorization contract |
| Row ownership | The repository filter, tenant discriminator or corresponding explicit policy |
| Caller-controlled query fields | A field-access policy that evaluates the caller's Criteria |
| Fields returned to the client | The authorized result shape |
| Archiving and deletion | Domain lifecycle and the operation that permits the transition |

Tenant filtering and the caller's selection must apply together to rows, counts and groups.
Tests for one endpoint should cover enumeration, a lookup by known identity, references and
writes. When the API can drop a caller-supplied filter or refuse an order, the consumer needs
to handle that outcome rather than assume the result matches the original request.

<a id="archive-selection"></a>

## Archive selection

An archivable entity keeps its identity and stored state after archive. The query's archive
mode controls search visibility. Lookup, restore, archive, delete and purge have separate
semantics. Treat deletion and purge according to the domain's retention obligations.

| Operation | Default behavior for an archivable model |
|---|---|
| Collection search, count, grouping and collection relation | Exclude archived items by default |
| Lookup by identity or a to-one relation | Include the record when it exists within the current data scope |
| `Criteria(archived="only")` | Select archived rows |
| `Criteria(archived="included")` | Select both live and archived rows |
| Selection explicitly references `archived_at` with no archive mode set | Use the explicit selection in place of the default archive mask |

When an archive mode is explicit, it composes with the filter. A fixed scope on a relation
still constrains its results. Authorize a lookup by ID even where the archive default
allows the archived record to be found.

[Field-access implementation](../../../sincpro_framework/ddd/) ·
[Tenancy](../../application_components/identity/tenancy.md) ·
[Record operations](../../application_components/records.md)
