# Criteria and query semantics

Criteria is the input language for asking a repository to retrieve records. Keep its values
separate from presentation state such as expanded groups, visible columns and list layout.
A service can use the same query contract from a script, a Feature or a generated client.

## Why pass a query as data?

A browser can express a request for open invoices sorted by due date without importing a Python
repository or sending SQL. The repository translates the request using its model and adapter.
The selection belongs to the caller; mandatory tenant and access constraints belong to the
service. Keeping them separate lets multiple clients share a query language without making
clients responsible for isolation.

| Part | Responsibility |
|---|---|
| Selection | Boolean expression determining which records match |
| Specification | Projections and relation data requested from the model |
| Order | Sort fields and directions |
| Pagination | Window, offset or cursor as supported by the reader |
| Grouping and count | Grouped result and counting behavior |
| Archive option | Exclude, include or select archived rows where supported |

<a id="selection"></a>

## Expressions and model validation

Conditions compare field values. Composite expressions combine conditions. Relation traversal,
including `Through`, asks a question over related records. Dynamic values are resolved at
execution where the API accepts them. Repository filtering can supply mandatory restrictions
in addition to the caller's selection. The gateway validates the input shape and the model
describes what can be selected, ordered or grouped.

Distinguish an invalid expression from a valid expression that uses unsupported fields.
Readers can report dropped parts. Consumer code should inspect that metadata where silently
broadening a search would give a wrong business result. Write permissions and record
ownership belong to [access policy](access.md).

## Read a page safely

A stable sort needs deterministic tie-breaking. Identify which count the caller requested
and which level a grouped page applies to. Carry the same scope across continuation calls.
Check how an archive option affects search separately from a lookup by a known ID. Validate
relation filters, archive modes, grouped totals and cursor behavior on both the intended
backend and any local evaluator used by the application.

[Criteria source](../../../sincpro_framework/ddd/criteria/) ·
[Criteria tests](../../../tests/ddd/criteria/) · [Repository examples](guide.md)
