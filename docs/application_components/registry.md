# Bounded-context registry

`registry` remembers the buses one process serves, in the order they were added. A bounded context
adds itself when it is configured; an entrypoint imports the context packages (the import builds
them) and reads the registry instead of naming every bus again.

## The problem: the list of contexts written in five places

A service hosts Billing, Catalog and Sales. Its REST gateway lists the three buses, its event
`Subscriber` lists them again, the cron process again, the MCP server again, and the test suite
again. A fourth context is added to two of the lists; events for it are never heard because the
subscriber's list was missed. When Sales moves to its own deployment, every list still names a bus
this process no longer serves.

## The engineering concept

A **Registry** ([Fowler, PoEAA](https://martinfowler.com/eaaCatalog/registry.html)): a well-known
object that other objects use to find common objects. Here the common objects are the bounded
contexts a process serves, and the registry is the single place an entrypoint reads them from.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| Django `INSTALLED_APPS` | A settings list the framework scans | Central, but a second list to maintain beside the imports |
| Spring component scanning | The container finds annotated classes | Automatic; discovery by classpath can include what was not meant to run |
| Odoo module loading | The server loads every installed module | Powerful; every module in every process |
| Naming buses in each entrypoint | Explicit lists | Clear; repeated and easy to miss |

## How Sincpro does it, and why

- **The import is the build order.** A context package configures its bus and calls
  `registry.add(billing)` once. An entrypoint imports the packages it wants and reads
  `registry.all()`. The registry never imports contexts and never sorts them, so there is no second
  ordering to keep in sync.
- **Only what this process serves.** A bus that only forwards (`hosted_by`, or the context map
  pointing elsewhere) is not remembered, and one that turns into a reference after it was added is
  dropped. When Sales moves out, every entrypoint stops serving it with no list to edit.
- **Names are unique per process.** Adding the same bus twice does nothing; a different bus under a
  name already taken raises `BoundedContextAlreadyRegistered`.
- **Creating a bus does not register it.** Tests build many buses under one name, so registration
  is an explicit `add`.
- **Process memory.** Each replica builds its own registry; a context hosted by another service is
  reached through the context map, not through this registry.

Discovery and publication are separate decisions: the registry says which contexts this process
serves; each gateway's `include`, `exclude` and exposure rules say which operations a caller can
reach ([entrypoint exposure](../entrypoints/README.md#exposure)).

```mermaid
flowchart LR
    Billing["billing/__init__.py<br/>registry.add(billing)"] --> Registry
    Catalog["catalog/__init__.py<br/>registry.add(catalog)"] --> Registry
    Registry --> Rest["RestGateway(registry.all())"]
    Registry --> Subscriber["Subscriber(*registry.all())"]
    Registry --> Cron["cron process"]
```

## Executable example

The example uses its own `Registry()` so it does not touch the process-wide `registry`:

```python
from sincpro_framework import BoundedContext, exceptions
from sincpro_framework.registry import Registry

served = Registry()
billing = BoundedContext("billing", log_after_execution=False)
catalog = BoundedContext("catalog", log_after_execution=False)

served.add(billing)
served.add(catalog)
served.add(billing)  # the same object again: nothing
assert [bounded_context.name for bounded_context in served.all()] == ["billing", "catalog"]
assert served.get("catalog") is catalog

try:
    served.add(BoundedContext("billing", log_after_execution=False))
    raise AssertionError("two buses shared a name")
except exceptions.BoundedContextAlreadyRegistered:
    pass

try:
    served.get("shipping")
    raise AssertionError("an unknown context was found")
except exceptions.BoundedContextNotRegistered:
    pass
```

## Reference

| Name | What it does |
|---|---|
| `registry` | The process-wide `Registry` (`sincpro_framework.registry`) |
| `Registry.add(billing)` | Remember a served bus; a reference is skipped; a second bus under a taken name raises `BoundedContextAlreadyRegistered` |
| `Registry.get(name)` | The bus under `name`; `BoundedContextNotRegistered` when none |
| `Registry.all()` | Every served bus, in the order added |
| `Registry.forget(name)` | Drop a name (tests rebuild the same name) |
| `name in registry`, `len(registry)` | Membership and size |

## What it does not do

- It does not import, discover or build contexts; the entrypoint's imports do.
- It does not decide what a gateway publishes.
- It does not span replicas or services.
- It is thread-safe for `add`, `get`, `all` and `forget`; it is not a dependency-injection container.

[Registry implementation](../../sincpro_framework/registry.py) ·
[Entrypoint exposure](../entrypoints/README.md#exposure)
