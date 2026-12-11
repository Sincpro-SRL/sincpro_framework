# Sessions

Use a session when a client needs to present the same opaque identifier on later calls.
The application decides which values to keep and checks what the caller may do with them.
The session facility owns storage, renewal, expiry and removal.

## What a caller can observe

| Operation | Result and consequence |
|---|---|
| `open(values)` | Creates a session with JSON-compatible values and returns its identifier. |
| `get(id)` | Returns a live session and renews its idle window. Returns `None` for a missing or expired session. A status poll that uses this method counts as activity. |
| `save(id, values)` | Replaces all values while preserving the identifier and opening time. Returns `None` if the stored value disappeared or changed before replacement. |
| `take(id)` | Consumes a live session in one operation. Concurrent callers compete for one result. Use this for a one-use code. |
| `close(id)` | Removes the stored session. Replicas using the same store and namespace observe the removal on subsequent reads. |

By default, a session expires after 30 days of inactivity. To require sign-in again even
for an active client, configure `at_most`. That limit is measured from opening.
With an eight-hour idle window and a seven-day absolute limit, a read one hour before
the seven-day deadline can extend the session only to that deadline.

## Choose the storage boundary

A session key combines the namespace and a hash of the identifier. The key itself
contains no tenant identifier. When enforcing tenant access, apply the service's
[tenancy policy](tenancy.md#tenant-access). Use the same shared backing and namespace
on replicas that serve the same sessions. An unavailable store raises `StoreUnavailable`;
a missing session on a reachable store returns `None`.

[Session implementation](../../../sincpro_framework/context/services/sessions.py) ·
[Lifecycle tests](../../../tests/context/test_sessions.py) ·
[Context store selection](../../core/context.md#store-selection)

## Executable examples

Run these blocks in order in one Python module. The documentation tests execute this sequence.

### Opening, reading, signing out

```python
from datetime import timedelta

from sincpro_framework import UseFramework
from sincpro_framework.context import KeyValueContexts, use_context
from sincpro_framework.data_layer.store import InMemoryKeyValue

mcp = UseFramework("sessions-mcp", log_after_execution=False)
mcp.store_context_in(KeyValueContexts(InMemoryKeyValue()))   # RedisKeyValue.from_url(url) on replicas

with mcp.context({"tenant_id": "acme"}):
    sessions = use_context().sessions()                  # 30 days unused, renewed at every use
    opened = sessions.open({"user_id": "ana", "odoo_token": "t0k"})

    found = sessions.get(opened.id)                      # its expiry moved: 30 more days
    assert found is not None and found.values["user_id"] == "ana"

    sessions.save(opened.id, {**found.values, "company_id": 3})   # same id, same opening
    sessions.close(opened.id)                            # signed out, on every replica
    assert sessions.get(opened.id) is None
```

### A code used once

```python
with mcp.context({"tenant_id": "acme"}):
    codes = use_context().sessions(idle_for=timedelta(minutes=5), namespace="oauth-codes")
    code = codes.open({"client_id": "claude", "redirect_uri": "https://claude.ai/callback"})

    assert codes.take(code.id) is not None
    assert codes.take(code.id) is None                   # used once
```
