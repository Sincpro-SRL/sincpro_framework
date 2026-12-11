# Sessions

A session keeps state across calls under a session identifier and namespace. The application establishes what opening and closing a session means. Configure the idle renewal and absolute limit for the caller and security policy.

Back the facility with storage shared by every replica that should read the same session. Choose a distinct namespace and lifetime for one-use codes or short-lived coordination, and verify the provider's semantics under retries.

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
