# `EntityReads[T]`

## 1. What it is for

Every read of one entity a screen needs — the record, several by id, a select by text, the list,
its history, a form's preview, the download — answered the way the entity says it is read
(`DEFAULT_*`). Use it instead of a `Feature` per read. Not for a read across entities or a report:
that is a `Query` of the context's own.

## 2. What the project writes

```python
class QueryGetOrder(Get[Order, ResponseOrder]): pass
class QueryOrders(Search[Order, ResponseOrders]): pass


@sales.feature([QueryGetOrder, QueryOrders])
@rest.resource("/orders")
class OrderReads(EntityReads[Order]):
    pass
```

A DTO per read it answers, each subclassing the framework's base with the entity and its answer.

## 3. What it gets

| DTO base | Role | What it answers |
|---|---|---|
| `Get[T, R]` | `get` | the record by its key (`id`), or `AggregateNotFound` |
| `GetMany[T, R]` | `get_many` | the records of `ids`, in that order |
| `LiteralSearch[T, R]` | `literal_search` | the short page a select shows for a text |
| `Search[T, R]` | `search` | the page a `Criteria` asks for — grouped when it groups |
| `DomainEvents[T, R]` | `events` | the record's events, oldest first |
| `PreviewEntity[T, R]` | `preview` | the record with a form's values, computed, nothing saved |
| `Export[T]` | `export` | every record the criteria matches, as CSV or Excel, streamed |

## 4. Its REST resource

`@rest.resource("/orders")`: `GET /orders` (search), `GET /orders/{id}`, `GET /orders/many`,
`GET /orders/lookup`, `GET /orders/{id}/events`, `GET /orders/export`, `POST /orders/preview`.
Fields of a `GET` travel in the query string, a criteria as JSON
([REST resources](../entrypoints/resources.md)).

## 5. Its events and notices

A read records nothing. A read DTO that says its topic (`notice_topic`, `Noticed`) is opened by
`GET /changes`; the write that changes the record tells that topic
([a stream of changes](../entrypoints/changes.md)).

## 6. What to override

| Method | When |
|---|---|
| `reads_from()` | the repository is not the dependency named `repository` |
| `get` / `search` / … | a read of the project's own over the same DTO — call `super()` for the rest |
| `drafts_by` | whose drafts a `Get(draft=True)` reads |

Not to override: `execute` (it routes each DTO to its read) and how a record is read — that is
the entity's `DEFAULT_*`, so every read and every wire answer it the same.

## 7. The trace of one request

```text
GET /sales/orders/0192…            FastApiGateway: {id} from the path, the rest from the query
  -> QueryGetOrder(id="0192…")     validated once
  -> sales bus                     access (auth), tenancy, interceptors
  -> OrderReads.execute -> get     the repository's read, by the entity's DEFAULT_READING
  <- ResponseOrder                 200, the record; 404 when it is not found
```

## 8. What `find_problems` checks

`api.find_problems()` names it when it is served on derived paths (`@rest()` on several DTOs)
instead of a resource.
