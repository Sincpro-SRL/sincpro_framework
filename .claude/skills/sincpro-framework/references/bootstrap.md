# Bootstrap — skeleton, import order, and typed dependencies

## The three files of a context

```
<bounded_context>/
  __init__.py                  # the bounded context FIRST, then import services
  infrastructure/
    dependencies.py            # <Ctx>DependencyContextType + register_dependencies
    framework.py               # typed Feature / ApplicationService + config_*_framework
  services/                    # one file per use case
    __init__.py                # re-imports every service module
  domain/                      # only if it has its own vocabulary
  adapters/                    # only if it talks to its own external system
```

`infrastructure/` and `services/` are mandatory. Do not create empty `domain/`/`adapters/` for
symmetry. Three repo variants (`domains/<ctx>/`, `apps/<ctx>/`, one context at the package root)
are in [module-structure.md](module-structure.md).

## `dependencies.py` — declare the adapters once

```python
from sincpro_framework import BoundedContext
from my_sdk.adapters import TokenAdapter, PaymentAdapter


class DependencyContextType:
    """Typing helper — gives Features/AppServices IDE autocomplete for injected deps.
    NOT instantiated; used only as a mixin."""

    token_adapter: TokenAdapter
    payment_adapter: PaymentAdapter


def register_dependencies(
    bounded_context: BoundedContext[DependencyContextType],
) -> BoundedContext[DependencyContextType]:
    bounded_context.add_dependency("token_adapter", TokenAdapter())      # named class, never a lambda
    bounded_context.add_dependency("payment_adapter", PaymentAdapter())
    return bounded_context
```

The attribute names on `DependencyContextType` **must** match the `add_dependency` names. A test
that executes a throwaway Feature reading every attribute is the check that wiring is complete —
see `unregistered_dependencies` in `sincpro_framework.test_environment.unit`.

## `framework.py` — the typed bases

```python
from sincpro_framework import (
    ApplicationService as _ApplicationService,
    DataTransferObject,
    Feature as _Feature,
    BoundedContext,
)
from sincpro_framework.ddd import Hook as _Hook

from .dependencies import DependencyContextType, register_dependencies


class Feature(_Feature, DependencyContextType):
    """Base Feature for this bounded context — typed deps included."""


class ApplicationService(_ApplicationService, DependencyContextType):
    """Base ApplicationService for this bounded context."""


class Hook(_Hook, DependencyContextType):
    """Base repository hook for this bounded context — only when it has hooks."""


def config_framework(name: str) -> BoundedContext[DependencyContextType]:
    bounded_context = BoundedContext[DependencyContextType](name)
    register_dependencies(bounded_context)
    return bounded_context
```

Define both bases even if the context has no ApplicationService yet — `sincpro_payments_sdk` does
exactly that. Do not add an ApplicationService because the base exists.

For a typed `self.context`, parameterize: `Feature[Command, Response, MyContext]`,
`Hook[MyContext]`.

## `__init__.py` — the order is load-bearing

```python
from .infrastructure.framework import ApplicationService, DataTransferObject, Feature, config_framework

billing = config_framework("billing")

# Import services AFTER creating the instance — decorators register against it.
from . import services  # noqa: E402, F401
```

`services/__init__.py` re-imports every service module, so `from . import services` registers all of
them. `isort` is configured not to reorder `__init__.py` for this reason.

After the services, in this order:

1. What needs the handlers or configures the bus: `billing.ignore_sentry_exceptions(...)`,
   interceptors, error handlers, `auth.on(billing)` (`sincpro-framework-core`,
   `sincpro-framework-auth`).
2. Gateways, in `entrypoints/`, last. Adding a bus to a gateway builds it — a wiring error surfaces
   there — and the first execution builds it too. A registration after that answers from the next
   execution, on a new generation of the bus.

A process with several contexts registers each bus once the instance exists
(`from sincpro_framework.registry import registry` then `registry.add(billing)`). The entrypoint
imports the context packages and reads `registry.all()`. Creating a `BoundedContext` does not add
it, and `fresh()` is not the registered bus until the project adds that generation. The registry
is this process, in add order; it does not build or sort the contexts. Another replica builds
its own (`docs/application_components/registry.md`).

## What the bus offers outside a Feature

- `billing.deps.token_adapter` — the same instance a Feature sees as `self.token_adapter`.
- `billing(Command(...), Response)` — execute.
- `billing.context({...})` — the context manager (`sincpro-framework-core`).

Inside a Feature/ApplicationService use `self.<name>`; outside, use `.deps`.

## Handler lifetime

One `Feature`/`ApplicationService` instance per `BoundedContext`, reused by every execution on every
thread. `self.context` is per call; everything else on `self` is shared. Keep request data in locals.

## Missing dependency

`unregistered_dependencies(billing)` (from `sincpro_framework.test_environment.unit`) returns
`{handler: [names]}` for every declared name nobody registered. Assert it is `{}` in a setup test.
See [testing.md](testing.md).
