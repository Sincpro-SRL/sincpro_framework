# The reads of one aggregate: `EntityReads`

A screen asks four things of an aggregate: one record, several records by key, the short
list a select shows for what the user typed, and a page by criteria. `EntityReads` answers the
four from what the entity answers about itself — its `DEFAULT_*` class methods
([Specification](specification.md)) — as one Feature registered for the DTOs a project names.

Nothing here is required. A Feature written by hand with `matching`, `detail_of` and
`repository.search` does the same; `EntityReads` is that Feature, written once.

## The shape

```python
from dataclasses import dataclass

from sincpro_framework.ddd import (
    TEXT,
    Any,
    Condition,
    Criteria,
    Entity,
    EntityReads,
    Get,
    GetMany,
    LiteralSearch,
    Operator,
    ResponsePaginatedQuery,
    ResponseRecord,
    ResponseRecords,
    Search,
    Sort,
)


@dataclass
class Account(Entity):
    code: str
    name: str = ""

    @classmethod
    def DEFAULT_ORDER(cls) -> tuple[Sort, ...]:
        return (Sort(field="code"),)

    @classmethod
    def DEFAULT_LITERAL_SEARCH(cls) -> Criteria:
        return Criteria(selection=Any(any=[
            Condition(field="code", operator=Operator.STARTS_WITH, value=TEXT),
            Condition(field="name", operator=Operator.LIKE, value=TEXT),
        ]))


class ResponseAccount(ResponseRecord):
    account: Account


class ResponseAccounts(ResponseRecords):
    accounts: list[Account]


class ResponseListAccounts(ResponsePaginatedQuery):
    accounts: list[Account]


class QueryGetAccount(Get[Account, ResponseAccount]):
    pass


class QueryGetManyAccounts(GetMany[Account, ResponseAccounts]):
    pass


class QueryFindAccounts(LiteralSearch[Account, ResponseListAccounts]):
    pass


class QueryListAccounts(Search[Account, ResponseListAccounts]):
    pass


@accounting.feature(
    [QueryGetAccount, QueryGetManyAccounts, QueryFindAccounts, QueryListAccounts]
)
class AccountReads(EntityReads[Account]):
    pass
```

The base of each DTO names the entity and the response, so the Feature reads both off the DTO
and nothing is declared twice. The DTOs and the responses have the names the project gives them:
nothing requires a prefix, and the records have their own name (`account`, `accounts`), never
`items`.

## The reads

| DTO | Carries | Answers | When nothing is there |
|---|---|---|---|
| `Get[T, R]` | `id`, `criteria` | `R(ResponseRecord)`: the one record whose `DEFAULT_GET_ID` is `id`, as `DEFAULT_READING` brings it | `AggregateNotFound` |
| `GetMany[T, R]` | `ids`, `criteria` | `R(ResponseRecords)`: a list in the order of `ids`, each as `DEFAULT_READING` brings it | the absent ids in `missing` |
| `LiteralSearch[T, R]` | `text`, `criteria` | `R(ResponsePaginatedQuery)`: `DEFAULT_LITERAL_SEARCH` filled, a page of 8, identity and display | an empty page |
| `Search[T, R]` | `criteria`, `format` | `R(ResponsePaginatedQuery)`: the page asked, as `DEFAULT_READING` brings it, in `DEFAULT_ORDER` — as JSON, or as Parquet (`format`, or `auto` past `parquet_above` records for a caller that reads it; [data analysis](../data_analysis/README.md#a-large-page-as-parquet)) | an empty page |
| `Export[T, Streamed]` | `criteria`, `format` | `Streamed`: every record the criteria matches, as Parquet, an Arrow stream or JSON Lines ([data analysis](../data_analysis/README.md#everything-as-a-file)), or as the CSV or Excel sheet an import reads back ([importing](importing.md#the-way-back-export-edit-import-again)), read a page at a time from one snapshot | an empty file |
| `DomainEvents[T, R]` | `id`, `names`, `criteria` | `R(ResponsePaginatedQuery)`: the record's events, oldest first, from the event class `R` holds | an empty page; `AggregateNotFound` when a key other than the identity finds no record |

### What the caller sends wins, part by part

What the entity answers is the default. The caller's `criteria` replaces each part it **names**
— `specification`, `order`, `pagination`, `count`… — and its `selection` adds to the read's own
filter (the key for a `Get`, the template for a select). This is `Criteria.replaced_by`.

| The caller sends | It reads |
|---|---|
| nothing, or `Criteria()` | exactly what the entity answers |
| `Criteria(specification=...)` | that specification, even one asking for more than `DEFAULT_READING` |
| `Criteria(order=(Sort(field="name"),))` | in that order |
| `Criteria(selection=active = true)` | the key **and** `active = true`: a `Get` of an inactive record is not found |
| `Criteria(archived="only")` | a list of the archived records; a `Get` finds an archived record without it ([archived records](archiving.md)) |

"Names" is what pydantic records as set (`model_fields_set`), not what differs from a default:
`Criteria(order=())` names the order on purpose. A scope merged with `merged_with` carries only
what either side named, so a list that adds a rule of its own to the caller's criteria still
reads the entity's defaults:

```python
@accounting.feature(QueryListAccounts)
class ListAccounts(EntityReads[Account]):
    def search(self, dto: QueryListAccounts) -> ResponseListAccounts:
        scope = Criteria(selection=Condition(field="active", value=True))
        return super().search(dto.model_copy(update={"criteria": scope.merged_with(dto.criteria)}))
```

The tenant is never such a rule: a value the caller sends is the caller's to forge. Tenancy
narrows every read of the store by the tenant the execution resolved and validated —
`Get`, `Search`, `LiteralSearch`, `Edit`, `Import` and `Export` alike, with nothing written
here ([tenancy](../tenancy/README.md)).

- **`GetMany` is a list, not a page.** No cursor and no count: every key asked is
  answered, or named in `missing`. A repeated key is answered once. An empty `ids` is an
  empty list.
- **`AggregateNotFound` is `not_found` on every wire**: 404 over REST, its own code over
  JSON-RPC, gRPC and MCP. An archived record, or one outside the scope the repository was
  narrowed to, is not found too.
- **`LiteralSearch` is the select.** The literal fills `DEFAULT_LITERAL_SEARCH`, and a blank
  literal is the first page in the entity's order (what the template asks besides the text
  still applies). The caller's `criteria` adds a filter or sets a page size.
- **`Search` is the list.** Each record comes as `DEFAULT_READING` brings it, in
  `DEFAULT_ORDER`, unless the criteria names its own. An entity whose reading is deep makes
  deep lists: a caller that wants a light one names a specification.
- **A `Search` whose criteria groups answers its groups too.** The same DTO, the same route,
  the same criteria with `grouping`: the answer gains `groups`, as many levels deep as
  `group_by` names — each group's `value`, its `display` when the value is the key of another
  record (`customer`, `customer.country`: the record's name, in the call's language), its
  `count` over the whole set, its `measures` and the `criteria` that opens it — and
  `groups_count`, how many groups the first level makes. A group
  of the deepest level, with a page of rows asked, also carries the `ids` of its first page and
  the `cursor` inside it. The records beside them are what the store answers for that criteria
  (on SQL, the first of every group on the page); a page of no rows reads none and still counts
  them. `groups` and `groups_count` go first on the wire, and are not written when nothing was
  grouped, so a client that reads the one array beside the envelope reads the groups. A store
  that cannot group (`Analyzes`) refuses the criteria.

```python
by_state = Criteria.model_validate({
    "grouping": {"group_by": [{"field": "state"}],
                 "measures": {"total": {"function": "sum", "field": "amount"}}},
    "pagination": {"limit": 20},
})
answer = bus(QueryListInvoices(criteria=by_state), ResponseListInvoices)
answer.groups        # [Bucket(value="paid", count=187, measures={"total": …}, ids=[…20], cursor="…"), …]
answer.groups_count  # 3
```

**Navigating a grouped list.** A list grouped by a field with many values — 2 300 members by
surname make 800 groups — is walked the way Odoo walks a grouped list, with nothing but the
criteria:

```python
# 1. a page of groups, how many there are, and no records: «1–80 of 800 groups»
first = {"grouping": {"group_by": [{"field": "surname"}], "pagination": {"limit": 80}},
         "pagination": {"limit": 0}}
# 2. «more groups»: the next page of the same level
more = first | {"grouping": first["grouping"] | {"pagination": {"limit": 80, "strategy": {"rows": 80}}}}
# 3. opening a group: its criteria, with the level below as a grouping of its own
below = bucket.criteria.model_dump(mode="json") | {
    "grouping": {"group_by": [{"field": "city"}], "pagination": {"limit": 80}},
    "pagination": {"limit": 0},
}
# 4. the rows of the group reached: its criteria, paged by its cursor
rows = bucket.criteria.model_dump(mode="json") | {"pagination": {"limit": 50}}
```

- `grouping.pagination` pages the **first** level; the levels below come whole for the groups on
  the page. The level below is paged by opening a group (step 3), where it is the first level.
- `groups_count` is counted by the store only when the page cannot tell: a page that came back
  short, or an empty first page, already says how many there are.
- The groups come in the grouping's `order` — a level's field, a measure or `count` — and their
  own value breaks a tie, so «more groups» never repeats a group or skips one.

`Get` and `GetMany` read as a page filtered by the key, not through `repository.get`. That
way the model's version (`model_version`) and the relations come back the same from every store,
and the answer is cut by the same specification a page is. A Feature that is about to change
the record reads it with `repository.get(id, detail=detail_of(Account))`, which hands back the
live aggregate.

### DomainEvents: a record's events

```python
class ResponseIssueEvents(ResponsePaginatedQuery):
    events: list[ProjectEvent]                  # the context's event class: where to read

class QueryIssueEvents(DomainEvents[Issue, ResponseIssueEvents]):
    pass

@project.feature([QueryGetIssue, QueryListIssues, QueryIssueEvents])
class IssueReads(EntityReads[Issue]):
    pass

project(QueryIssueEvents(id=issue_id))                             # every event, oldest first
project(QueryIssueEvents(id=issue_id, names=["project.issue.v1.closed"]))   # only those wire names
project(QueryIssueEvents(id=issue_id, criteria=Criteria(
    selection=Condition(field="created_at", operator=Operator.GTE, value=start),
)))                                                                 # since a moment
```

- **On the record's own reads**, beside `Get`, `GetMany`, `LiteralSearch` and `Search`; whatever
  guards the entity's reads guards its history.
- **The type is the class the DTO names**, never what a caller sends: the events are filtered by
  `entity_type = "Issue"` and `entity_id = <identity>` together, so a `Sandbox` and a `Workspace`
  that share the id `dev-1` never mix.
- **`id` is the record's key**, as `Get` reads it. When `DEFAULT_GET_ID` names another field,
  the record is read first and its identity is what the events name. A blank `id` is refused
  (422): it would read every event about no record.
- **Where the events live** is the class the response holds: the context's base event, or a
  narrower class (`events: list[IssueClosed]`) to read only those. A response that does not hold
  a `DomainEvent` is refused, naming it.
- **`names`** selects the events whose wire name is one of them (`name in names`); a single
  name works as a one-item list. A name no class records answers no rows — it is not checked
  against the classes imported, which may not be yet.
- **Oldest first** (`id`, a UUIDv7); the caller's criteria lays over it — its `selection` adds, its
  `order` and `pagination` replace (`order=Sort.parse("-id")` for newest first).
- **Several records at once** — an issue with its runs — is `history_of(issue, *runs)`: the
  criteria a `Search` on the context's event class reads them with, each by its type and
  identity.
- **A screen reads it with no code of its own.** Each event answers its `name` first — which
  event it is —, and the contract of the context's event class labels every field a log shows:
  the envelope's (`Evento`, `Cuándo`, `Tipo de registro`, `ID del registro`, …) and each event's
  own as its class labels it (`reason` → `Motivo`). A grouping offers what means something to a
  person — the event, the moment, the record — and never the trace ids or the versions.
- **Who the record was, and who did it**, travel on every event its record records:
  `entity_display` — its `DEFAULT_DISPLAY`, the field called `name` by default, when it happened —
  and `actor` — the context's `user_id`. «Se eliminó Ana Pérez — por juan» still reads after the
  row is gone. `entity_display` is empty when the entity shows nothing beside its identity: a
  screen shows the id then. A ref to the record (`billing.Member:0192…`) is resolved by its own
  `Get` ([references](../core/references.md)).

## The caller's drafts

A form's record that is not saved yet — see [edits.md](edits.md) — is read the same way, when the
caller asks for it:

```python
QueryGetInvoice(id="0192…", draft=True)              # the caller's draft of it, else the stored one
QueryListInvoices(criteria=criteria, drafts=True)    # the caller's drafts, by the same criteria
```

A draft goes out exactly as the stored record does for the same criteria — the fields its
specification names, the same definition — and `draft` says it is one: its version, and `stale`
when the stored record moved on since it started. Without `draft=True` a read never answers a
draft: business logic never reads values nobody saved. Whose a draft is, the context says
(`drafts()`, overridable); `EntityEdits` answers these reads and the edits in one Feature.

## Extending

| To | Do |
|---|---|
| Act before or after one read | Override `get`, `get_many`, `literal_search` or `search` and call `super()` |
| Key the caller's drafts otherwise | Override `drafts()` — `use_context().drafts(by=["session_id"])` |
| Read from a dependency not called `repository` | Override `reads_from()` and return it, typed |
| Act around every use case, from outside the class | An interceptor on the bus |
| Replace the whole Feature | `@accounting.feature(QueryGetAccount, replaces=AccountReads)` |

```python
@accounting.feature([QueryGetAccount, QueryFindAccounts])
class AccountReads(EntityReads[Account]):
    ledger: Repository
    audit: AuditTrail

    def reads_from(self) -> Repository:
        return self.ledger

    def get(self, dto: QueryGetAccount) -> ResponseAccount:
        answer = super().get(dto)
        self.audit.viewed(answer.account.id)
        return answer
```

One Feature answers any subset of the four. A DTO it does not answer is refused by name.

## Why this shape

- **Typed DTOs, not a generated resource.** A generic resource (`bus.expose(Account)`) would
  hide the DTOs that the catalog, the OpenAPI, MCP and the tests all name. Here the project
  names them, and every interceptor, permission and entrypoint treats them as any other DTO.
- **Two DTOs for one and for many, not one that changes shape.** An `id: str | list[str]`
  publishes a union response that every client has to branch on, and «not there» means 404 for
  one record and a `missing` list for many. Two DTOs make each contract exact, and one
  implementation sits behind both.
- **Reads only.** A write in DDD carries an intent (`CommandConfirmInvoice`), not a shape to
  overwrite, so writes are not generated.
