# Row scope, fields and archive lifecycle

Permissions decide **which operations** a caller may run. Record rules and field rules decide
**which data** those operations touch: which rows of an aggregate a caller reads and writes, and
which fields of them it sees and changes. `AccessControl` declares both; the guard applies them on
every call, for the identity in play, on every repository (SQL and in memory).

## The problem: the list is filtered, the detail is not

A sales app shows each seller only their own orders. The list endpoint filters by `seller_id`.
Then a detail endpoint is added, and a seller who knows another order's id reads it. Then an
export, a grouped total by customer and an MCP tool are added, each by someone who did not know
about the filter. The margin column is hidden in the web UI, but the JSON still carries it.

The filter was written in the endpoint. It belongs to the data: every read of `SalesOrder`, by any
path, for this caller.

## The engineering concept

- **Row-level security**: the store, not each query, restricts the rows an identity sees, as in
  [PostgreSQL row security policies](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)
  and Odoo's [record rules](https://www.odoo.com/documentation/17.0/developer/reference/backend/security.html#record-rules).
- **Field-level access** (column security, Odoo's `groups=` on fields): a field is visible or
  writable only with a given right.
- **Attribute-based access control** ([NIST SP 800-162](https://csrc.nist.gov/pubs/sp/800/162/upd2/final)):
  the decision reads attributes of the subject (who is calling) and of the resource (the row).

## How the industry solves it, and the alternatives

| Approach | Where the rule lives | Trade-off |
|---|---|---|
| Filter in each endpoint | The handler | Simple; every new read path must remember it |
| Database RLS (PostgreSQL policies) | The database session | Strong; one database engine, identity passed as session settings, no in-memory tests |
| Odoo record rules + field groups | The ORM, per model | Every ORM read applies them; tied to Odoo's ORM |
| Policy engine (OPA, Cedar) | An external service | Central and auditable; a network hop per decision, rules outside the code |

## How Sincpro does it, and why

- **Declared once, applied to every read.** `auth.record_rule(Aggregate, condition, granted_by=,
  name=)` is turned into a data filter the repository adds to every read for that aggregate:
  `Get`, `Search`, exports, previews, drafts, MCP tools and the project's own
  `repository.search`. It holds on SQL and in memory, so tests see what production does.
- **Grants add up, restrictions all hold.** A rule with `granted_by` grants: a caller meeting the
  requirement reads what its condition names, and grants combine with OR (a seller who also
  supervises reads every order). A rule without `granted_by` restricts every caller, and
  restrictions combine with AND. A caller meeting no grant of an aggregate reads none of it.
- **The condition reads the verified identity, never the context.** A condition is an expression, a
  `Criteria`, or a function of the `Identity` (`lambda me: Condition(field="seller_id",
  value=me.subject)`). It never reads a context value, which a caller could write.
- **Writes are judged too.** Writing a record outside the caller's rules is `PermissionDenied`.
  The system (`security.as_system(reason)`) reads and writes every record.
- **Field rules guard the caller boundary.** `auth.field_rule(Aggregate, read=, write=)` names each
  field with what it takes. A caller without it never receives the field in an answer, export,
  preview or draft; a filter on it is dropped; an order, measure or grouping on it is refused; and
  a form that changes it is `PermissionDenied`. A field a caller may not read it may not change.
  The code's own reads stay the code's: a Feature that reads `margin` and returns it in its own
  DTO answers it, because the Feature declared that answer.

```mermaid
flowchart LR
    Caller["identity (ana, SELL)"] --> Guard["guard"]
    Guard --> Rules["record rules → data filter<br/>own orders OR every order<br/>AND never private"]
    Rules --> Read["every read of SalesOrder"]
    Read --> Answer["answer"]
    Guard --> Fields["field rules → margin needs READ_MARGIN"]
    Fields --> Answer
```

## Executable example

Sellers read their own orders, supervisors every order, nobody a private one; the margin needs its
own permission.

```python
from dataclasses import dataclass
from decimal import Decimal

from sincpro_framework import DataTransferObject, Feature, ReadOnly, UseFramework
from sincpro_framework.auth import AccessControl, Permission
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Condition,
    Criteria,
    Entity,
    EntityReads,
    ResponsePaginatedQuery,
    Search,
)
from sincpro_framework.ddd.criteria import Sort
from sincpro_framework.runtime.testing import granting


class SalesPermission(Permission):
    SELL = "sales.sell"
    SUPERVISE = "sales.supervise"
    READ_MARGIN = "sales.margin.read"


@dataclass
class SalesOrder(Entity):
    number: str = ""
    seller_id: str = ""
    private: bool = False
    margin: Decimal = Decimal("0")


auth = AccessControl[SalesPermission]()
auth.record_rule(
    SalesOrder,
    lambda me: Condition(field="seller_id", value=me.subject),
    granted_by=SalesPermission.SELL,
    name="own orders",
)
auth.record_rule(SalesOrder, granted_by=SalesPermission.SUPERVISE, name="every order")
auth.record_rule(SalesOrder, Condition(field="private", value=False), name="never private")
auth.field_rule(SalesOrder, read=lambda o: {o.margin: SalesPermission.READ_MARGIN})

sales = UseFramework("sales", log_after_execution=False)
sales.add_dependency(
    "repository",
    MemoryRepository().add(
        SalesOrder(number="O-1", seller_id="user:ana", margin=Decimal("10")),
        SalesOrder(number="O-2", seller_id="user:bea", margin=Decimal("20")),
        SalesOrder(number="O-3", seller_id="user:ana", private=True, margin=Decimal("30")),
    ),
)
auth.on(sales)
```

The project's own read is narrowed by the record rules, with no filter written in it:

```python
class QueryOrderNumbers(ReadOnly):
    pass


class ResponseNumbers(DataTransferObject):
    numbers: list[str]


@sales.feature(QueryOrderNumbers)
class OrderNumbers(Feature):
    def execute(self, dto: QueryOrderNumbers) -> ResponseNumbers:
        found = self.repository.search(SalesOrder, Criteria(order=(Sort(field="number"),)))
        return ResponseNumbers(numbers=[one.number for one in found])


with granting(SalesPermission.SELL, subject="user:ana"):
    assert sales(QueryOrderNumbers(), ResponseNumbers).numbers == ["O-1"]
with granting(SalesPermission.SUPERVISE, subject="user:boss"):
    assert sales(QueryOrderNumbers(), ResponseNumbers).numbers == ["O-1", "O-2"]
```

A built-in read leaves the margin out of the answer for a caller without `READ_MARGIN`:

```python
class ResponseOrderPage(ResponsePaginatedQuery):
    orders: list[SalesOrder]


class QuerySearchOrders(Search[SalesOrder, ResponseOrderPage]):
    pass


@sales.feature(QuerySearchOrders)
class Orders(EntityReads[SalesOrder]):
    pass


with granting(SalesPermission.SELL, subject="user:ana"):
    seen = sales(QuerySearchOrders(), ResponseOrderPage).model_dump(mode="json")
assert [one["number"] for one in seen["orders"]] == ["O-1"]
assert all("margin" not in one for one in seen["orders"])

with granting(
    SalesPermission.SUPERVISE, SalesPermission.READ_MARGIN, subject="user:boss"
):
    seen = sales(QuerySearchOrders(), ResponseOrderPage).model_dump(mode="json")
assert sorted(one["margin"] for one in seen["orders"]) == ["10", "20"]
```

## Reference

| Name | What it does |
|---|---|
| `AccessControl.record_rule(aggregate, condition=None, granted_by=None, name="")` | A row rule; with `granted_by` it grants, without it restricts every caller |
| `AccessControl.field_rule(aggregate, read=None, write=None)` | Field requirements, written through the entity (`lambda o: {o.margin: ...}`) |
| `RecordRule` / `FieldRule` | The declared rules (`sincpro_framework.auth.access_control.domain.data_access`) |
| `security.as_system(reason)` | Reads and writes every record for one block |
| `granting(*permissions, subject=)` | Test helper (`sincpro_framework.runtime.testing`): run as an identity holding them |
| `describe()` / `verify()` | List the rules; name a rule over a field the aggregate lacks |

<a id="archive-selection"></a>

## Archive selection

An archivable entity (`ArchivableMixin`) keeps its identity and state after it is archived. The
archive mode of a `Criteria` controls search visibility; a lookup by identity never skips an
archived record.

| Operation | Default for an archivable model |
|---|---|
| Collection search, count, grouping and collection relation | Excludes archived records |
| Lookup by identity, or a to-one relation | Includes the record when it is within the caller's rules |
| `Criteria(archived=Archived.ONLY)` | Archived records only |
| `Criteria(archived=Archived.INCLUDED)` | Live and archived together |
| A selection naming `archived_at` with no archive mode | The explicit selection replaces the default |

Record rules apply to archived records the same as to live ones.

## What it does not do

- It does not decide which operations a caller may run; that is `@auth.requires` on the use case
  ([identity](../../application_components/identity/README.md)).
- Field rules do not rewrite what a Feature returns in its own DTO; they guard the caller's input
  and the framework's answers.
- A rule's condition never reads the execution context; it reads the verified identity.
- It is not database RLS: a client connecting to the database directly is outside it.

[Data access rules](../../../sincpro_framework/auth/access_control/domain/data_access.py) ·
[Data access tests](../../../tests/auth/test_data_access.py) ·
[Tenancy](../../application_components/identity/tenancy.md) ·
[Record operations](../../application_components/records.md)
