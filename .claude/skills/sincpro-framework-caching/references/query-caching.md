# A Query's answer: `bus.cache.queries`

Deeper, in the framework repo: `docs/application_components/reliability/cache-idempotency.md`.

```python
from datetime import timedelta

from sincpro_framework.data_layer.caching import QueryCachePolicy

caching = billing.cache.queries(QueryBalance, QueryCachePolicy(ttl=timedelta(minutes=5)))
# partitioned by tenant

with billing.context({"tenant_id": "acme"}):
    first = billing(QueryBalance(customer_id="c1"), ResponseBalance)
    again = billing(QueryBalance(customer_id="c1"), ResponseBalance)
assert first == again
```

It registers an interceptor around the Query, so it
reaches the Query however it is executed — HTTP, MCP, another ApplicationService. It needs the
handler already registered (`TypeError` otherwise) and its `execute` to declare a return type;
called after the bus was built, it caches from the next execution. **Only Queries** — nothing refuses a
Command, but a Command decides from the database, never a cache.

## The key

The bus, the Query and its values written canonically, the hash of the response's JSON Schema — a
deploy that changes the answer's shape never reads the old one —, the answer's owner and the context
keys the policy varies by:

- **Owner** — `owned_by`: the tenant (`tenant_id`, `tenant_ids`) when the policy names none, so two
  tenants never share an answer; `owned_by=()` for reference data every tenant shares.
- **`vary_by`** — keys that partition further within the owner: a branch, a locale.
- **Caller** — under auth's record or field rules, a digest of the verified identity the rules were
  computed for and the tenant it acts in: no caller is served an answer computed for another.

Owner and `vary_by` read **context keys only**. A guarded bus writes the identity's tenant there and
tenancy the tenant it resolved; a service with neither gives it with a context provider:

```python
from sincpro_framework.plugins.auth import security

@billing.context_provider(gives=["tenant_id"])
def tenant_of_the_caller(context):
    return {"tenant_id": security.identity.tenant}
```

## Invalidation is the mechanism; ttl is the safety net

The repository notes every aggregate a unit of reading touched (`get`, `search`, `count`, relations,
a hand-written statement by its tables) — those are the answer's **tags**. Each tag has a version in
the store; invalidating is one `increment`, and an answer whose tags moved is not served.

```python
with billing.context({"tenant_id": "acme"}):
    repository.save(Invoice(id="i2", customer_id="c1", total=50))
    caching.invalidate(Invoice)
```

On SQL, `invalidate_on_commit(database, caching)` invalidates every aggregate a commit wrote —
**after the commit**, never at the flush, never on a rollback. Writes of other processes arrive as
their domain events: `caching.invalidated_by({InvoiceIssued: [Invoice]})` is a bus to hand the
`Subscriber` beside the others.

An answer that read nothing a repository noted, and declares no `depends_on`, is answered and never
cached — there would be nothing to let it go by (a warning on the `sincpro_framework.data_layer.caching`
logger on every such call). A Query that reads through an HTTP adapter or a raw connection declares what it depends on:

```python
QueryCachePolicy(ttl=timedelta(minutes=5), depends_on=[Invoice])   # invalidating Invoice lets it go
```

A write that does not reach `invalidate`, `invalidate_on_commit` or `invalidated_by` — a
`MemoryRepository` save, a script on a raw session, another service — leaves answers stale until
their ttl. `invalidate(Invoice)` also invalidates `Invoice`'s base classes; `invalidate()` with no
argument lets go of every answer of this namespace.

## `QueryCachePolicy`

```python
policy = QueryCachePolicy(
    ttl=timedelta(minutes=5),
    jitter=0.1,                          # spread ±10 %
    stale_for=timedelta(minutes=1),      # served past the ttl while one caller recomputes
    early_expiry=1.0,                    # XFetch
    wait_for_others=timedelta(seconds=2),
)
```

One caller recomputes a missing or expiring answer — whoever wins the store's atomic `add` on its
lock; the others serve the stale answer or wait a moment.

## Several Queries of one bounded context

```python
billing.cache.queries(QueryBalance)                                   # a minute, on billing's store
billing.cache.queries(QueryStatement, QueryCachePolicy(ttl=timedelta(minutes=5), vary_by="branch"))
billing.cache.queries(QueryCurrencies, QueryCachePolicy(ttl=timedelta(hours=1), owned_by=()))
invalidate_on_commit(database, billing.cache.queries())               # the same for all of them
```

One per bus, under its name, on the store its context is stored in — so a write made from any context
invalidates on that store.

## Several contexts, one store

```python
caching = billing.cache.queries()
caching.invalidate()        # billing's answers only; those of the other contexts stay
caching.enabled = False     # every billing query runs its use case, nothing cached
caching.policies()          # what is cached and how
```

Each bounded context caches under its own name.

## Related API

`bus.cache.queries(Query, QueryCachePolicy)` answers what holds them: `.invalidate(Aggregate | None)`, `.invalidated_by({Event: [Aggregate]})`, `.depends_on(query)` (the
tags the answer held for that query instance depends on), `.policies()`.

`QueryCachePolicy(ttl, owned_by=None, vary_by=(), stale_for=0, jitter=0.1, early_expiry=1.0,
depends_on=(), max_bytes=1 MiB, wait_for_others=2 s)`; `ttl` is required; `owned_by=None` is the
tenant, `()` every tenant's.
