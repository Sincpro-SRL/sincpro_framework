# Sessions

A session is a sign-in that lasts while it is used. The service holds what it knows of it, and the client
holds an identifier that says nothing. Closing it ends it at once, on every replica.

## The problem: the tablet that was lost

A cashier signs in on a tablet, sells for eight hours and signs out. That night the tablet is lost. With a
signed token that is good for thirty days, signing out took nothing away: whoever finds the tablet goes on
selling until the token runs out. A token of ten minutes would do less harm, and then somebody has to ask
the cashier to sign in again in the middle of a queue of customers.

## The engineering concept

- [Server session state](https://martinfowler.com/eaaCatalog/serverSessionState.html): the service holds the
  state, and the client the key to it. The opposite is
  [client session state](https://martinfowler.com/eaaCatalog/clientSessionState.html), where the client
  carries all of it, as a signed token does.
- A session has two ends, and the
  [guide of OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html) names
  both: the **idle** timeout, that each use moves, and the **absolute** one, that nothing moves.
- Its identifier is a secret. It is long and random, so nobody guesses it, and the service stores its hash.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| A signed token (JWT) | The client carries who it is, and until when | Nothing to read in each call. Nobody can take it back before it ends |
| Sessions of [Django](https://docs.djangoproject.com/en/stable/topics/http/sessions/) or Express | A row in a database or in Redis, with its key in a cookie | Taken back at once. They are the web framework's: a queue or an MCP client has none |
| The session of an identity provider | The provider holds it for all its applications | One sign-in for everything. Each application has to be told of a sign-out |

A service may use two of them: short tokens, and a session behind that renews them. That is what a
`TokenIssuer` does, and [accounts](accounts.md#what-a-session-holds-and-the-tenant-it-works-in) says how.

## How Sincpro does it, and why

- **It lives where the context saves.** Its place is the section `sessions` of the
  [context's store](../../core/context.md#store-selection): one line puts it in the Redis that every replica
  shares, and there is nothing else to configure.
- **Each use gives it its time again.** `get` moves its end without writing it again. Who works every day
  never signs in twice, and a session nobody uses ends by itself.
- **It may have an end that use does not move.** With `at_most`, the most active client signs in again after
  that long.
- **The store never has the identifier.** It has a hash, so a copy of the store opens no session.
- **What works once is taken, not read.** `take` reads it and removes it in one step: of two callers with the
  same code, one gets it.
- **It is of no wire.** A use case, a REST route, an MCP server and a queue use the same object.

```mermaid
sequenceDiagram
    participant Client
    participant Service
    participant Store as Store of the context
    Client->>Service: signs in
    Service->>Store: open(values): saved under a hash, for 30 days
    Service-->>Client: the identifier
    Client->>Service: a call, with the identifier
    Service->>Store: get(id): the values, and 30 days more
    Client->>Service: signs out
    Service->>Store: close(id): gone for every replica
```

## Executable example

### Open, read, sign out

```python
from datetime import timedelta

from sincpro_framework import BoundedContext
from sincpro_framework.context import Session, store_context_in, use_context
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue

store_context_in(InMemoryKeyValue())                     # RedisKeyValue(redis), with replicas
sales = BoundedContext("sessions-sales", log_after_execution=False)

with sales.context({"tenant_id": "acme"}):
    sessions = use_context().sessions()                  # 30 days with no use, and no other end
    opened = sessions.open({"user_id": "ana", "till": 3})

    found = sessions.get(opened.id)                      # and its end moved: 30 days more
    assert isinstance(found, Session) and found.values == {"user_id": "ana", "till": 3}

    changed = sessions.save(opened.id, {**found.values, "till": 4})      # the same id and opening
    assert changed is not None and changed.opened_at == opened.opened_at

    sessions.close(opened.id)                            # signed out, on every replica
    assert sessions.get(opened.id) is None
    assert sessions.save(opened.id, {"user_id": "ana"}) is None          # never brought back
```

### A shift, and never more than a week

```python
from datetime import UTC, datetime

from sincpro_framework.context.adapters.stores import KeyValueContexts
from sincpro_framework.test_environment.unit import ManualClock

clock = ManualClock(datetime(2027, 1, 4, 8, 0, tzinfo=UTC))      # a Monday, moved by hand
by_hand = KeyValueContexts(InMemoryKeyValue(now=clock.now))
tills = use_context().sessions(timedelta(hours=8), at_most=timedelta(days=7), store=by_hand)
tills.now = clock.now

used, abandoned = tills.open({"user_id": "ana"}), tills.open({"user_id": "luis"})
for _ in range(27):                                              # every six hours, for 162 hours
    clock.advance(hours=6)
    assert tills.get(used.id) is not None
assert tills.get(abandoned.id) is None                           # nobody used it in eight hours

last = tills.get(used.id)
assert last is not None and last.expires_at == used.opened_at + timedelta(days=7)    # not 8 hours more
clock.advance(hours=6)
assert tills.get(used.id) is None                                # a week, however much it was used
```

### A code that works once

```python
codes = use_context().sessions(idle_for=timedelta(minutes=5), namespace="sign-in-links")
link = codes.open({"email": "ana@acme.example"})

assert codes.take(link.id) is not None
assert codes.take(link.id) is None
```

## Reference

### Where they are, and how long they last

| Written | Answers |
|---|---|
| `use_context().sessions()` | Those of the store of the context, 30 days with no use |
| `.sessions(idle_for=…)` | Another idle time. `None`: until it is closed |
| `.sessions(at_most=…)` | An end that no use moves, counted from the opening |
| `.sessions(namespace="tills")` | A set apart: the ids of one are nothing in another |
| `store_context_in(redis, sessions=another)` | A store for the sessions alone |

### `Sessions`

| Operation | Answers |
|---|---|
| `open(values)` | A new `Session`. The values are JSON: text, numbers, booleans, lists and mappings of them |
| `get(id)` | The session, with its end moved. `None` when there is none or it ended |
| `save(id, values)` | The session with other values, the same id and the same opening. `None` when it is gone: one that was closed meanwhile does not come back |
| `take(id)` | The session, read and removed in one step. One caller of many gets it |
| `close(id)` | Nothing. It is gone |

`Session` has `id`, `values`, `opened_at` and `expires_at`, which is `None` when it has no end.

### When the store does not answer

`open`, `get`, `save`, `take` and `close` raise `StoreUnavailable`, which every wire answers as *try later*.
A session that cannot be read is not the same as one that does not exist, and that one answers `None`.

## What it does not do

- **It does not say who is calling.** Whoever opens it decided that. Who may sign in is
  [authentication](authentication.md), and what they may do, [grants](grants.md).
- **A question is a use.** A screen that asks every minute whether the session is alive keeps it alive.
- **It does not know the sessions of a person.** To sign somebody out of every device, use the ones of
  [accounts](accounts.md), which has them by person.
- **The company is not in its key.** What a session may see of each one is of [tenancy](tenancy.md).

[Sessions](../../../sincpro_framework/context/services/sessions.py) ·
[Tests](../../../tests/context/test_sessions.py) ·
[The store of the context](../../core/context.md#store-sections) · [Accounts](accounts.md)
