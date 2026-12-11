# Hard rules — and the incident each prevents

`UseFramework` is not a style preference. It is what produces, for free: a Sentry/GlitchTip event on
every unexpected exception, a trace span per Feature, and typed dependency injection of the context.
A parallel "execute this for me" path throws those away. The symptom is a production incident with
nothing in Sentry and no span to open. That already happened once.

## 1. Every use case runs on the bus

A use case is a `Feature` or an `ApplicationService` registered with `@bus.feature(Command)` /
`@bus.app_service(Command)`. Not a homemade dispatcher (`run()`, `_TOOLS`, a dict of classes), not a
function that takes `feature_bus` as an argument.

```python
# ✅
@bus.feature(CommandCreateContact)
class CreateContact(Feature):
    def execute(self, dto: CommandCreateContact) -> ResponseCreateContact: ...
```

If you find yourself writing a registry next to `@bus.feature`, stop: the bus already is one.

## 2. Reuse is a Command on the injected bus

A use case reuses another by importing its **DTOs** (its Command and Response) and executing the
Command on the bus it already has.

```python
# ✅ same context
created = self.feature_bus.execute(CommandCreateContact(...), ResponseCreateContact)

# ✅ another context's bus, injected in dependencies.py
connection = self.common_mcp(CommandResolveTenantConnection(...), TenantConnection)
```

| Forbidden | What to do instead |
|---|---|
| `def contact_command(...)` in `create_contact.py`, imported elsewhere | Import `CommandCreateContact`; build it at the call site |
| `def existing_contact(feature_bus, ...)` | Execute the Command; the Feature's raise **is** the answer |
| Importing the Feature/ApplicationService **class** from another service | Import its DTOs only — calling the class bypasses the bus: no span, no error report, no interceptors, no auth |
| A `lambda` dependency | A named class (or named factory) in `dependencies.py` |
| A function in `domain/` whose first argument is an adapter | An adapter on the bus; domain is vocabulary |
| Any module-level `def` in `domain/`, even a pure one | A method on the type it constrains (below) |
| Any module-level `def` in `services/`, or a helper module there two use cases import | `services/` holds Features and ApplicationServices only: the rule goes to the domain type it constrains, the read stays in each handler, a step reused is a Feature an ApplicationService composes |

Recognise the smell in review: `from ...services.<other> import <a handler class or a function>`, a function
whose first argument is `bus`/`feature_bus`/a client, or a comment saying "thin wrapper so other
services don't repeat this". That comment is the confession.

### Rules live on the type they constrain

A pure rule about a model is a **method of that model**. The call site then names its owner, and
there is one place to look for everything a concept enforces.

| The rule | Its form | Example |
|---|---|---|
| Validates or normalises a raw value, no instance yet | `@staticmethod` | `Tenant.check_id(tenant_id)`, `User.normalize_email(email)` |
| Builds the model from another representation | `@classmethod` | `HostAddress.parse("ssh://…")`, `WorkspacePaths.of(root)`, `EventEntry.of(event)` |
| Reads or changes the record's own fields | instance method / property | `invoice.post()`, `workspace.paths`, `tenant.ensure_active()` |
| Several fields rendered or computed together | a value object with a method | `Brief(instruction=…, branch=…).render()` instead of a 7-parameter function |
| A question over many records | a method on the collection | `invoices.outstanding()` |

```python
# ❌ loose functions: who owns the rule?
def check_tenant_id(tenant_id: str) -> str: ...
def parse_host_address(address: str) -> HostAddress: ...

# ✅ the rule on its type
@dataclass
class Tenant(Entity):
    tenant_id: str = ""

    @staticmethod
    def check_id(tenant_id: str) -> str: ...


class HostAddress(DataTransferObject):
    @classmethod
    def parse(cls, address: str) -> "HostAddress": ...
```

One aggregate per file in `domain/`, the file named after it. Odoo models are the exception to the
`@staticmethod` form — the Odoo conventions forbid it there and win in an Odoo repo.

## 3. Service files export only DTOs

```python
# ✅ another service may import these
from ...services.create_contact import CommandCreateContact, ResponseCreateContact

# ❌ never
from ...services.create_contact import CreateContact, contact_command, existing_contact
```

`services/__init__.py` imports every service module; importing the package is what registers the
Features (a side effect). It may re-export DTOs, never handler classes. Never `OldFeature =
NewFeature`. DTO names are free — `Command*`/`Response*` is the Sincpro convention, not a rule the
framework checks; what it checks is that nobody imports a handler class or a function from a
service module (`layer_violations`, rule `services-reused-through-bus`).

## 4. `domain/` is vocabulary, not I/O

`domain/` imports only `domain/` — its own, or a lower context's — and `sincpro_framework.ddd`. A
function that takes a client/store/gateway is I/O wearing a domain name. The discriminator: *would
replacing this with something equivalent change business behaviour?* Yes → adapter; no →
infrastructure. DTOs, aggregates, value objects, ports (`Protocol`) the use cases call, pure rules
and policy constants are domain. A `Protocol` only an adapter calls (the contract a facade holds
its implementations by) is the adapter's, in its folder. Detail: [context-boundaries.md](context-boundaries.md).

## 5. One bus per context, built before services import

`@bus.feature(Command)` runs at import time against the instance. Import `services` **after**
`config_*_framework(...)`. The bus is built by its first execution or by the first gateway it is
added to, and a wiring error surfaces there. A registration after that still answers — from the
next execution, on a new generation of the bus — so a module can be installed at any time
(`docs/core/composition.md`); registering first and building gateways last keeps wiring errors at
startup. See [bootstrap.md](bootstrap.md).

## 6. `self` holds dependencies, not request data

A handler instance is built once per generation of the bus and reused by every execution, on every
thread; a registration after the build makes a new generation with new instances. Anything written to
`self` inside `execute` is shared between concurrent calls. `self.context` is the exception — it is
isolated per call.

```python
# ❌ request data on self — concurrent calls read each other
def execute(self, dto):
    self.order = self.repository.get(dto.order_id)
    return self._total()

# ✅ request data in locals
def execute(self, dto):
    order = self.repository.get(dto.order_id)
    return self._total(order)
```

## 7. Unique Command names across buses that can be called together

Two contexts registering `CommandAuthenticate` on buses reachable together is a collision the
framework may not catch. Name by design (`CommandCreateQREconomico`, not `CommandCreateQR`).

## 8. Expected errors are declared, unexpected ones must reach the reporter

An expected error subclasses the base that says **who caused it**, and declares what it is when
that is not the base's kind. Every wire maps the kind to its own code (REST status, JSON-RPC code,
gRPC status), so no project writes its own exception handler:

| Base | Who caused it | Kind | The caller |
|---|---|---|---|
| `ProgrammingError` | the developer: the code or its configuration | `internal` | fixes the code |
| `ClientError` | the caller: what it sent is wrong | `invalid` | fixes the request |
| `DomainError` (`sincpro_framework.ddd`) | a rule of the business says no | `domain` | shows the answer |
| `ServiceUnavailableError` | a dependency did not answer | `unavailable` | retries later |
| `OutcomeUnknownError` | sent, and no answer came back | `unknown_outcome` | verifies, then retries |

All of them are `FrameworkError`s; anything else is a crash — `internal`, reported with its
traceback, nothing of it told to the caller.

```python
from sincpro_framework.ddd import exceptions as ddd_exceptions
from sincpro_framework import exceptions


class InvoiceNotFound(exceptions.ClientError):
    failure_kind = exceptions.FailureKind.NOT_FOUND


class InvoiceDoesNotBalance(ddd_exceptions.DomainError):
    pass
```

Expected traffic (validation, "already exists", auth) raises a `ClientError` or a `DomainError`:
an answer, not a fault — no Sentry, an `info` line, `sincpro.fault="false"`. Faults must reach Sentry — that is why the
Feature runs on the bus, not in a helper. Do not swallow a Feature's exception in a wrapper outside
the bus.

**The error-handler trap:** what a handler returns becomes the bus's answer. A handler written only
to *watch* (`lambda error: log.error(error)`) returns `None` and silently swallows the failure.
Re-raise to delegate to the next handler.

## 9. `entrypoints/` exposes; it never registers

`entrypoints/` builds gateways and, at most, hand-written routes that translate a body into a
Command and call the bus. It never creates a `UseFramework`, never declares `@bus.feature` /
`@bus.app_service`, and never writes `@app.exception_handler`. A use case that exists only to get a
route is a second surface: MCP, RPC and the tests do not see it, and it is registered only if that
router module happened to be imported. To publish an existing use case, decorate its handler in
`services/` (`@rest.post(...)`, `@mcp()`, …) and add the bus to a gateway —
`sincpro-framework-entrypoints`.

## 10. Handlers inherit the context's own bases

Every bounded context wraps `Feature` and `ApplicationService` once, in its `framework.py`, with
its `DependencyContextType` — and `Hook` too when it has repository hooks. Its handlers inherit
those bases, never the framework's directly:

```python
# framework.py
from sincpro_framework import ApplicationService as _ApplicationService
from sincpro_framework import Feature as _Feature

from .dependencies import DependencyContextType


class Feature(_Feature, DependencyContextType):
    """Base Feature of this bounded context."""


class ApplicationService(_ApplicationService, DependencyContextType):
    """Base ApplicationService of this bounded context."""


# services/issue_invoice.py
from my_context import Feature                   # the context's own, not sincpro_framework's
```

- The base is where the context's dependencies are typed, once: every handler gets `self.<dep>`
  with autocomplete, and a dependency renamed is renamed in one place.
- Both bases exist even before the context has an ApplicationService.
- `as _Feature` / `as _ApplicationService` / `as _Hook` are the one accepted import alias: the
  context's base takes the framework's name, so the framework's needs another on that line only.
- Typing `self.context` uses the third parameter, `Feature[Command, Response, Context]` — all three
  parameters or none; `Feature[Command, Response]` is a `TypeError`.

## Review checklist

- Every use case is `@bus.feature` / `@bus.app_service`; nothing dispatches by hand.
- No import of a handler class or a function from another service module.
- No function in `services/` or `domain/` whose first argument is a bus or a client.
- Nothing in `services/` but Features and ApplicationServices with their DTOs: no module-level `def`, no helper module.
- `dependencies.py` registers named instances; `DependencyContextType` names match.
- Every handler inherits the context's own `Feature` / `ApplicationService` / `Hook` from `framework.py`.
- Nothing request-scoped is written to `self`.
- Errors subclass the base that says who caused them (`ClientError`, `DomainError`, …), with `failure_kind` when it differs; no exception handler in the project.
- `entrypoints/` holds gateways only.
- `layer_violations("<package>") == []` and `import_cycles("<package>") == []` in the suite
  ([testing.md](testing.md)).

## Related

- [context-boundaries.md](context-boundaries.md) — dependency direction, `common/`
- [module-structure.md](module-structure.md) — where each file goes
- `sincpro-framework-core` — error handlers, interceptors, the context manager
