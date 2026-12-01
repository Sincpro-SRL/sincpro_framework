# Data filters — a rule every read applies and every write is checked against

A data filter is what EF Core calls a *global query filter*, ABP a *data filter* and Hibernate
`@Filter`: a condition the store adds to every read of the aggregates it applies to, read when
the statement runs, and checked against every record written. It knows nothing of tenants,
owners or states; tenancy is one filter, auth's record rules another
([auth](../auth/README.md#the-data-a-caller-may-touch-record-rules-and-field-rules)). Its column
half is the [field access](field-access.md): the fields an execution may not read, nor change.

## What it is

```python
class OnlyPublished(DataFilter):
    name = "published"

    def criteria(self, aggregate):
        if "state" not in getattr(aggregate, "__annotations__", {}):
            return None                                  # not this aggregate
        return Criteria(selection=Condition(field="state", value="published"))

    def stamp(self, record):                             # optional: fill a new record
        ...
```

| Member | Meaning |
|---|---|
| `name` | what `DataFilters.disabled(name)` turns off |
| `criteria(aggregate)` | what every read of `aggregate` adds — `None` when it does not apply; read per statement, so a `FromContext` value or `use_context()` is the request's own |
| `stamp(record)` | fills what a new record leaves empty, before the write is checked |
| `guards_writes` | `True` (the default): a record saved or removed outside is refused — an isolation; `False`: a default view |
| `guards_history` | `False` (the default): a record's history is read by its identity, narrowed by what filters the events themselves; `True`: the record is found within reach first, archived too — for a filter no event answers for (auth's record rules) |
| `refusal(record)` | what that refusal raises — `ProgrammingError` by default; tenancy answers *not found* |
| `write_criteria(aggregate)` | what a record written must answer and what a write by criteria reaches — `criteria` by default; narrower for a filter that reads wider than it lets write (a catalog every tenant reads and none writes) |
| `immutable(aggregate)` | the fields a stored record keeps — none by default; tenancy answers the tenant field |
| `refusal_of_change(aggregate, field)` | what changing one of them raises — `ProgrammingError` by default |
| `references(record)` | what a record points at that must be within reach — each a `Reach(field, aggregate, ids, criteria)`; none by default; tenancy answers every `EntityID[X]` of a partitioned `X` |
| `refusal_of_reference(record, reach, missing)` | what pointing out of reach raises — an `InvalidValue` on the field by default |

## How it is used

Two places, each a decision of its own:

```python
# for a block of an execution — and everything it calls: what a use case decides
with DataFilters.applied(OnlyPublished()):
    repository.search(Articles)

# for every read of a store, whoever reads it: a rule of the data itself
database = Database(url, filters=[OnlyPublished()])
memory = MemoryRepository(filters=[OnlyPublished()])   # the same rule in tests

with DataFilters.disabled("published"):       # off for this block only
    repository.search(Articles)
```

What a block applies or turns off lives in the execution context: the nearest block decides,
a nested Feature, a hook, a thread handed the context and an async call inherit it, and nothing
of it leaves the process. The block is a transparent scope kept in this process — a write to
the context as a mapping inside it lands on the call's scope, and a context store saves nothing
of it. Tenancy is a filter applied by the use cases that ask for it
([tenancy](../tenancy/README.md)).

Every door of the store reads through it:

- a repository's reads — `get`, `browse`, `search`, `count`, measures, groupings, exports;
- a Feature called inside another one's unit of work;
- a plain session: `unit.session.execute(select(Article))`, and ORM `update`/`delete`;
- the relations loaded from a filtered record.

Every flush stamps the new records and refuses one outside a filter that guards writes,
whichever door the write took, and a stored record whose immutable field changed — the value it
had read from SQLAlchemy's history of the record. A bulk `update`/`delete`, `update_all`,
`remove_all` and an upsert reach only what the filters let write, and `update_all` setting an
immutable field is refused. What a write points at is taken under the filters of its block and
judged when the transaction commits — one read per aggregate, as a deferred foreign key: a record
and the one it names are written in either order, and a refusal leaves the commit undone. The
store in memory judges a write outside a unit of work at once, its own batch counting as held. The fingerprint of a read — what a query cache keys by — includes the
filters with the request's values.

A record's history (`DomainEvents`) is read where the record is: when a filter the execution
applied guards history and narrows the aggregate (`DataFilterState.hides_history`), the record
is found within reach — in the trash too — before its events are read: a history never tells
what its record's reads hide. A record no longer stored is then read with that filter off, or as
the system. A record no store answered — one built from a draft — is handed back only when the
filters the execution applied admit it (`DataFilterState.admits`).

## Edges

What SQLAlchemy never sees as ORM is not filtered: `text()`, a Core statement on a `Table`,
`search_sql`. An ORM `insert(Model).values(...)` and the values of an `update(...).values(...)`
are not checked either — the rows an UPDATE reaches are filtered, what it sets is the code's.
A repository's `save` flushes at once, so it is judged by the filters of the block it ran in; an
object added to a plain session is judged when that session flushes, by the filters active then.
An upsert is bounded by what the active filters let write: a key held outside is skipped, never
taken. A filter naming a field the aggregate cannot answer is refused (`ProgrammingError`) rather
than dropped — a filter silently left out reads wide. The store in memory hands back the record it
holds, so it knows what a record had only when a copy is saved over it — the way a stale write
is exercised against it. A record saved or removed over one it holds under the same identity,
which the filters that guard writes leave out — a record created under the identity of another
caller's — is refused with the filter's refusal of the record written, never of the one held:
the database's unique key refuses it there, and nothing stored is told.

## Why both

A filter applied to a block is the use case's decision, in sight where it is made. A filter on
the store is the data's own rule, for whoever touches the database — beside the stamping and the
change tracking. `narrowed(scope)` remains: a narrowing of one repository view, by hand.
