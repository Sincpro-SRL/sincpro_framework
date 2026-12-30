# Settings

A project's configuration is **one document**: its YAML file plus the environment. A **shape** is a
`SincproConfig` class that declares, with types, what a part of the service needs.
`build_config_obj(Shape, file, path)` resolves a shape against the document once, at import, and
answers a validated, typed object. The whole project, one bounded context or any subset is a shape.

## The problem: a value nobody can explain

Billing runs in development, staging and production. The tax API key differs per environment, the
database differs per context, and one bounded context needs a different invoice prefix. Without a
single resolution rule the values come from three places (a YAML file, `os.environ` read inside an
adapter, a default in code). A typo in a YAML key silently falls back to a default, and when
production uses the wrong database nobody can say where the value came from.

## The engineering concept

- **Store config in the environment** ([The Twelve-Factor App, III](https://12factor.net/config)):
  what differs between deploys is supplied by the deployment, never committed with the code.
- **Typed configuration objects**, as in [pydantic-settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/)
  and Spring Boot's [`@ConfigurationProperties`](https://docs.spring.io/spring-boot/reference/features/external-config.html):
  configuration is a validated object, and a wrong or missing value fails at startup, not on the
  first request that reads it.
- **Hierarchical override (cascade)**: a general value is overridden by a more specific section,
  like CSS or Spring profiles.

## How the industry solves it, and the alternatives

| Approach | How | Trade-off |
|---|---|---|
| Django `settings.py` | A Python module of globals | Flexible; untyped, read anywhere, hard to scope per component |
| pydantic-settings | A model read from environment variables and `.env` | Typed; no file hierarchy, no per-context sections |
| Spring Boot | `application.yml` + profiles + typed properties | Rich; one framework-wide namespace |
| Reading `os.environ` in adapters | Each adapter reads what it needs | No validation, no single place to see the configuration |

## How Sincpro does it, and why

- **One document, one rule.** YAML and environment are merged into one document; every shape
  resolves against it the same way. There is no second source to forget.
- **A section per bounded context, with a cascade.** `path="shop.billing"` reads the `billing`
  section under the project's section. A field the context **inherits** from a shared shape takes
  the nearest section above that sets it (`environment` set once at `shop:` reaches every
  context); a field the context **declares** itself is read only from its own section. A context
  that re-declares a shared field owns it. This lets each context own its configuration and move to
  another service with it.
- **Secrets from the environment.** `$ENV:NAME` in the file reads a variable at resolution;
  `<PREFIX>__PATH` variables (with `env_prefix` on the root shape) set any value by path without
  touching the file. `Secret[str]` masks the value in `repr` and logs; `.get_secret_value()` reads it.
- **Validated once.** One pydantic call: everything missing or wrong is one `ValidationError` with
  full paths. A field with no default that the environment does not supply stops the import.
- **Provenance.** `describe_settings(obj)` answers each value with where it came from (the file and
  section, inherited from a section, an environment variable, or the default), so "where does this
  value come from" is one call.
- **Settings are a dependency.** A context receives its settings object through
  `add_dependency("settings", ...)`, like any adapter, so a test swaps a copy.

```mermaid
flowchart LR
    File["shop.yml"] --> Doc["document"]
    Env["environment<br/>$ENV:NAME · PREFIX__PATH"] --> Doc
    Doc --> Section["section shop.billing"]
    Section --> Cascade["cascade: inherited fields<br/>from the nearest section above"]
    Cascade --> Validate["pydantic, once"]
    Validate --> Object["BillingSettings + sources"]
```

## Executable example

A shared shape, a billing shape that inherits it, and a secret from the environment:

```python
import os
from enum import StrEnum
from pathlib import Path

from sincpro_framework.settings import (
    Secret,
    SincproConfig,
    build_config_obj,
    describe_settings,
)


class Environment(StrEnum):
    DEV = "dev"
    PROD = "prod"


class SharedSettings(SincproConfig):
    environment: Environment = Environment.DEV
    database_url: str = "sqlite://"


class BillingSettings(SharedSettings):
    invoice_prefix: str = "F"
    tax_api_key: Secret[str]


Path("shop.yml").write_text(
    """
shop:
  environment: prod
  database_url: postgresql://db/shop
  billing:
    invoice_prefix: FAC
    tax_api_key: $ENV:TAX_API_KEY
"""
)
os.environ["TAX_API_KEY"] = "k-123"
billing = build_config_obj(BillingSettings, "shop.yml", "shop.billing")

assert billing.environment == Environment.PROD
assert billing.database_url == "postgresql://db/shop"
assert billing.invoice_prefix == "FAC"
assert billing.tax_api_key.get_secret_value() == "k-123"
assert "k-123" not in repr(billing)
```

Where each value came from:

```python
sources = {row.path: row.source for row in describe_settings(billing)}
assert sources["environment"] == "inherited from shop"
assert sources["invoice_prefix"] == "file shop.yml at shop.billing"
assert sources["tax_api_key"] == "env TAX_API_KEY"
```

## Reference

| Name | What it is |
|---|---|
| `SincproConfig` | Base of every shape; a pydantic model that resolves `$ENV:` values |
| `build_config_obj(Shape, file, path)` | Resolve `Shape` at the dotted `path` of the document; validate once |
| `$ENV:NAME` | A YAML value read from environment variable `NAME` |
| `env_prefix` | `ClassVar[str]` on the root shape: `<PREFIX>__<PATH>` variables set values by path |
| `Secret[T]` | A masked value; `.get_secret_value()` reads it |
| `describe_settings(obj)` | Each value's `path`, `type`, `value` and `source` (`SettingDescription`) |
| `FrameworkSettings` | The framework's own settings (log, OTLP, Sentry, release); a shared shape may inherit it |
| `SINCPRO_FRAMEWORK_CONFIG_FILE` | Environment variable naming another file for the framework's own settings |
| `settings_scope_violations` | Test helper (`sincpro_framework.test_environment.unit`): a context reading another context's section |

## What it does not do

- It is not a dependency-injection container; settings reach a context through `add_dependency`.
- It is not a secrets manager: `Secret` masks a value the environment supplied; storing and
  rotating it is the deployment's.
- It is not for values that change per request or at runtime; those are data or execution context.
- Unknown YAML keys are ignored: the field falls back to its default. `describe_settings` shows
  `default` as the source, which is how a typo is found.
- `$ENV:` is resolved only as a field's whole value, not inside a dict or list.
- Use `StrEnum` for closed options: shapes store an enum's value, so a plain `Enum` member never
  compares equal.

[Settings implementation](../../sincpro_framework/settings/) ·
[Settings tests](../../tests/settings/) · [Context stores](context.md#store-selection)
