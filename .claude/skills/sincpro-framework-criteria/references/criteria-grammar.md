# Criteria grammar

```json
{
  "selection":         {"all": [{"field": "pages", "operator": ">", "value": 200},
                            {"any": [{"field": "kind", "operator": "in", "value": ["book", "paper"]},
                                     {"negate": {"field": "title", "operator": "like", "value": "draft"}}]}]},
  "order":         [{"field": "pages", "descending": true}, {"field": "title"}],
  "pagination":    {"limit": 20, "strategy": {"token": "eyJ…"}},
  "specification": {"title": {}, "author": {"specification": {"name": {}}}},
  "grouping":      {"group_by": [{"field": "author_id"}, {"field": "printed_at", "grain": "month"}],
                    "measures": {"pages": {"function": "sum", "field": "pages"}}},
  "count":         "capped",
  "archived":      "excluded",
  "meta":          true
}
```

| Part | What it says | Notes |
|---|---|---|
| `selection` | a `Condition`, `all`/`any`/`negate` of more, or `through` a relation | also accepted as a JSON string (how it survives a URL) |
| `order` | a list of `{"field", "descending"}` | the identity is appended as tiebreaker; a record without a value comes first ascending and last descending |
| `pagination` | `limit` (default 50) and `strategy` | `{"token": …}` is a `Cursor` (default), `{"rows": n}` an `Offset` |
| `specification` | field → criteria, recursive | what to bring back; relations named here are resolved |
| `grouping` | `group_by`, `measures`, `where_measures`, `order`, `pagination` | used by `group_by_levels`, by `search` for "a page per group", and answered by the generic `Search` as `groups` |
| `count` | `none`, `capped` (default), `exact` | |
| `archived` | `excluded` (default: live only), `only`, `included` | archivable entities only; a read by id finds archived records anyway; unset + a selection naming `archived_at` → the selection decides |

Unknown keys are refused: `op`, `desc`, a top-level `limit` or `grouping.by` raise a
`ValidationError` naming them, so a typo never silently falls back to a default. Use the names
above exactly. A caller that must accept extra keys (a link written against an older schema)
reads with `Criteria.model_validate(value, context=TOLERANT)` (`from sincpro_framework.ddd.criteria import TOLERANT`), which leaves them out.

## In Python

The nodes carry the names the JSON uses, from `sincpro_framework.ddd`: `Condition`, `All`, `Any`,
`Not`.

```python
from sincpro_framework.ddd import All, Condition, Criteria, Operator, Pagination, Sort

Criteria(
    selection=All(all=[
        Condition(field="state", value="draft"),                       # operator defaults to "="
        Condition(field="total", operator=Operator.GT, value=100),
    ]),
    order=Sort.parse("-total,number"),
    pagination=Pagination(limit=20),
)
```

`Sort.parse("-total,number")` turns URL-style ordering into `(Sort(total, descending), Sort(number))`.
It is a Python helper: the JSON `order` is always the list form. `Condition.value` is required;
`between` takes `[low, high]`, `in`/`not in` take a list, `is null` takes `true`/`false`.

## Operators by type

| Type (from the annotation) | Operators |
|---|---|
| `str` | `=` `!=` `like` `starts with` `in` `not in` |
| `int` | `=` `!=` `<` `<=` `>` `>=` `between` `in` `not in` |
| `float`, `Decimal`, `date`, `datetime` | `=` `!=` `<` `<=` `>` `>=` `between` |
| `bool` | `=` |
| `uuid.UUID` | `=` `!=` `in` `not in` |
| `list[str]` | `contains` `not contains` `=` `!=` |
| `MultiLanguage` (`TranslatedText` column) | `like` (across every language) |
| any `… \| None` field | `is null` as well |
| embedded, many2one, one2many, many2many | none: filter by the key (`author_id`), a scalar |

`page.meta` publishes exactly these per field (`ops`), so a client builds its filter form from the
answer.

A value is read as what its field holds before any store sees it: `"1000"` → `1000` for a number,
`7` → `"7"` for a text, a moment with no zone in UTC. `= null` asks for the records without a
value and `!= null` for the ones with one; `null` is no member of an `in` or a `not in`. A number
larger than the column holds is still compared: nobody has it, everybody is below it. What no field
of that type could hold (`"seven"`, a list, an object) is dropped as `bad_value`.

A day belongs to a clock, the context's `timezone`. Over a `datetime` field a day is the whole of
it there — `<= "2026-03-07"` and `between` count what happened that night, `=` any moment of it —,
written (`"2026-03-07"`, a `date`), alone or in a `between`, or read when the filter runs (`today`, a
named period, the start of one). A value that says a time (`"2026-03-07T15:00:00"`) is that moment. Over a `date` field a moment is the day it is there. The dynamic ones
are read alike by the store, a form's hint, a data filter judging a write and `Evaluation.holds`.

`contains` asks for one member exactly as written (`"raw"` is not `"Raw"`), while `like` ignores case
and accents. `in []` is nobody; `not in []` leaves nobody out, the empty ones neither. A list that is
filtered often wants a GIN index on PostgreSQL —
`Index("group_member_ids", "member_ids", postgresql_using="gin")` over a `TypedJson(list[str])`
column —: `contains` is written `@>` there, and reads the index.

## `dropped`: never a 400 — for `selection` and `specification`

```json
"dropped": [{"field": "legacy_flag", "reason": "unknown_field"},
            {"field": "made_at",     "reason": "unsupported_operator"},
            {"field": "row_count",   "reason": "bad_value"},
            {"field": "title",       "reason": "not_expandable"}]
```

A criteria lives in URLs and saved readings, which outlive the schema they were written for, so an
unanswerable condition is removed and reported and the request still runs. A dropped filter always
*widens* the result: tell the client, and never rely on a server-side condition you have not seen
survive. Scopes that must hold go through `repository.narrowed(...)`, which refuses instead.

What is **raised** (`InvalidCriteria`, kind `domain`: every gateway answers 422, do not remap it by hand): ordering by an unknown or unorderable
field, an unknown measure function, a `where_measures` name outside the measures, a grouping by
nothing, a `where_measures` value its measure could not answer (`count > "many"`), a `percentile` on
SQLite.

## How two criterias merge

`mine.merged_with(theirs)` is total, so two readings never disagree quietly:

| Part | Law |
|---|---|
| `selection` | AND — both restrictions hold |
| `specification` | intersection — a mask can only take away |
| `order` | `theirs` when it set one, else `mine` |
| `pagination` | `theirs` when it differs from the default, else `mine` with `theirs`' strategy |
| `grouping` | `theirs` when it groups, else `mine` |
| `count` | `theirs` |
| cursor | never carried over from `mine`: it belongs to one ordering over one filter |

The axis rule for building a filter from query parameters: `?origin=a&origin=b&runs=none` means
`origin IN (a, b) AND runs = none`. Repeated parameter = OR within one field; different parameters
= AND. Do not build a set algebra.

## Query and ResponsePaginatedQuery

`Query` is the Command base: one field, `criteria: Criteria = Criteria()`.
`ResponsePaginatedQuery` is the answer base: `cursor`, `count`, `model_version`, `dropped`, plus
**exactly one** field of the subclass's own holding the records (two raise `ProgrammingError`).
`ResponseX.of(page, criteria)` fills it and applies the specification on the wire: each record shows
the named fields plus its identity, a to-one as an object or `null`, a to-many as
`{"items", "count", "cursor"}`. Inside the process the records stay full typed aggregates.

The same pair is what the other side of a cross-context relation (`Relation.bus`) implements.

## Crossing a relation: `through`

`{"through": "lines", "selection": {"field": "qty", "operator": ">", "value": 10}}` — some record the
relation holds answers the inner selection (`Through(through="lines", selection=...)` in Python).
Composes inside `all`/`any`/`negate` and another `through`. The inner fields are the related
record's, checked against its model; a loss comes back with its path (`lines.colour`). SQL: a
correlated `EXISTS` (foreign key, to-one, or through a many-to-many's table), the relation's scope
applied inside and, for a to-many, the archived left out (a to-one reaches its archived record).
A relation of a class with itself — the children of a category, the manager of an employee — is
crossed like any other. Only a relation the store keeps is crossed (`navigable` in
`Meta`); a resolver/bus relation is dropped as `not_navigable`. A relation in the `specification`
never filters parents — `limit: 0` there brings no records of it and every parent.

A filter a caller writes looks only at related records the caller may read: with a data filter that
hides a customer, no order is found by that customer's name. The condition of a data filter itself
looks at every record it names, so a rule may read what its caller may not.
