# Capability map — one line per capability, and the owner

Use this to find the owner of a task. The **skill** column names a skill in this skill set, or a
reference of this router. The **package** column is the module inside `sincpro_framework/`, which
is installed with the package and is the source of truth. The **deep doc** column is a page in the
framework repo (`docs/…`, where every example runs as a test); it is not shipped with the package,
so read it only when the framework repo is at hand.

| Capability | Package | Skill | Deep doc (framework repo) |
|---|---|---|---|
| Bus, Feature, ApplicationService, DTO | `use_bus.py`, `sincpro_abstractions.py`, `bus.py` | `sincpro-framework` | README, `docs/core/README.md` |
| Money: an amount in its currency that behaves as a Python number — `+ - * /`, `sum()`, `==`/`hash`, ordering, `round()`, `f"{m:.2f}"`, `float()`; a bare int/float/Decimal is an amount of its own currency (floats by their digits); exact in 60 digits until rounded; `allocate`/`split` without losing a cent; `convert` by an `ExchangeRate` (dated, sourced, stored beside the transaction); `totals`/`average` for reports; ISO 4217 by code or any `Currency(code, decimals)` (crypto, points); a metric of it labelled by currency; rates by date behind the `ExchangeRates` port; an amount with its equivalents in N currencies, each rate frozen as stated, read by code like a translated text and stored as one JSON column the database sums by currency — company/group/report currencies, price lists by hand, revaluation as a new value (`MultiCurrency`); an Entity keeps either in `TypedJson` (`Money`, `Currency`, `ExchangeRate`, `MultiCurrency`, `ExchangeRates`, `InMemoryExchangeRates`, `CurrencyMismatch`, `ExchangeRatesContract`) — never a float for an amount, never two currencies added | `ddd/money.py`, `ddd/exchange_rates.py` | `sincpro-framework` | `docs/core/money.md` |
| A text in several languages: `MultiLanguage("Factura", en="Invoice", es_BO="...")` — read by a BCP 47 tag with RFC 4647's fallback (`in_("es-BO")` → es-BO → es → default), `str()` in the call's language (`ContextKey.LANG`), a `Mapping` still; JSON `{"default": …, "es-BO": …}`; what an Entity's/enum's labels (`translations()`, `field(metadata={"label": …})`, `choice_translations()`) and `TranslatedText` read as — a plain dict is taken too | `ddd/multi_language.py` | `sincpro-framework-persistence` | `docs/core/language.md` |
| Registry of one process | `registry.py` | [bootstrap.md](bootstrap.md) | `docs/application_components/registry.md` |
| A process and the loops it runs | `entrypoints/entrypoint/workers.py` | `sincpro-framework-operations` | `docs/entrypoints/workers.md` |
| Dependency injection + typing | `use_bus.py` (`add_dependency`, `deps`), `ioc.py` | [bootstrap.md](bootstrap.md) | README "Recommended Infrastructure Structure" |
| Folder layout, repo variants | — | [module-structure.md](module-structure.md) | `docs/core/README.md` |
| Boundaries, `common/`, domain vs adapters | `test_environment/unit/analysis/architecture.py` (the checks) | [context-boundaries.md](context-boundaries.md) | `docs/core/README.md` |
| The context: `use_context()`, the tree of levels, threads, providers, stores, propagation, execution identity | `context/` | `sincpro-framework-context` | `docs/core/context.md` |
| Interceptors + `replaces=` | `bus_pipeline/interceptors/` | `sincpro-framework-core` | `docs/core/interceptors.md` |
| Call another service over HTTP: finite timeout, the framework's errors, retry only when repeatable (`HttpClient`, `HttpStatusError`) | `infrastructure/http_client/` | `sincpro-framework-core` | `docs/application_components/reliability/http-client.md` |
| Circuit breaker for an adapter or a bus hosted elsewhere (`CircuitBreaker`, `CircuitOpen`) | `infrastructure/circuit_breaker/` | `sincpro-framework-core` | `docs/application_components/reliability/circuit-breaker.md` |
| Rate limit in front of a use case or around a dependency's quota — refused or paced (`RateLimiter`, `RateLimited`) | `infrastructure/rate_limiter/` | `sincpro-framework-core` | `docs/application_components/reliability/rate-limits.md` |
| Error handlers | `error_handler.py` | `sincpro-framework-core` | README "Error Handling" |
| Object storage: objects by key on any store, and publications of them by id — time, uses, read or write; no URL — open, take once, expiring objects, upload-then-claim with one id, bytes whole to process or by parts to pass on (`stream`, `direct`: a proxy that holds one part, or the storage's own URL), a URL a user gave read straight into the store within a size, a time, redirects and hosts (`fetch`, `FetchRefused`, `FetchFailed`), an upload taken only of the types and size its publication allows, judged by its magic bytes (`upload`, `validate`, `FileType`, `sniff`, `FileRefused`), public objects at a URL for good — a CDN's or the gateway's `/media` with ETag and Range (`public_prefix`, `public_url`) (`ObjectStorage`, `ObjectStore`, `S3CompatibleObjectStore`, `LocalObjectStore`, `ObjectRef`, `StoredObject`, `ObjectStream`, `Publication`, `Grant`, `Access`, `Refusal`) — not filesystems (NFS, SMB) | `data_layer/object_storage/` | [capability-map.md](capability-map.md) | `docs/application_components/object-storage.md` |
| Dry run: a Command that says what it would do (`DryRunnable`, `preview`, `Preview`) | `sincpro_abstractions.py`, `bus.py` | `sincpro-framework-core` | `docs/application_components/dry-run.md` |
| Failure classification and the problem every wire draws (`DomainError`, `failure_kind`, `Problem`, `NextStep`, `problem_of`, `refine_problem`) | `ddd/exceptions.py`, `common/failures/` | `sincpro-framework-entrypoints` | `docs/core/failures.md` |
| Settings / configuration per context | `settings/` | `sincpro-framework-settings` | `docs/core/settings.md` |
| Aggregates, tables, repository, UoW | `ddd/`, `data_layer/orm/` | `sincpro-framework-persistence` | `docs/core/persistence/guide.md` |
| Repository capabilities, aggregate views, shared UoW | `ddd/repositories/`, `data_layer/orm/sqlalchemy/` | `sincpro-framework-persistence` | `docs/core/persistence/README.md`, `docs/core/persistence/transactions.md` |
| Transactional numbering | `ddd/repositories/numbering.py`, `data_layer/orm/sqlalchemy/adapters/numbering.py` | `sincpro-framework-persistence` | `docs/core/persistence/guide.md` |
| Criteria, Specification, pagination, count | `ddd/criteria/`, `ddd/query.py` | `sincpro-framework-criteria` | `docs/core/persistence/criteria.md`, `specification.md` |
| Relations (FK / id-list / bus / function) | `ddd/entity/relations.py`, `data_layer/orm/` | `sincpro-framework-persistence` | `docs/core/persistence/guide.md` |
| Hooks + archive/audit/change-tracking mixins | `ddd/repositories/hooks.py`, `ddd/entity/mixins/` | `sincpro-framework-persistence` | `docs/core/persistence/hooks.md`, `lifecycle.md` |
| Domain events (record/publish/subscribe) | `ddd/events/`, `event_driven/` | `sincpro-framework-domain-events` | `docs/application_components/events.md` |
| Change tracking | `ddd/entity/mixins/` | `sincpro-framework-domain-events` | `docs/application_components/events.md` |
| Event sourcing + event store | `ddd/entity/mixins/event_sourced.py`, `data_layer/orm/` (`template_table.event_table`, `map_events`) | `sincpro-framework-domain-events` | `docs/application_components/events.md` |
| Publisher, forwarding, publish on commit | `ddd/events/mixins/`, `ddd/repositories/publication.py`, `event_driven/entrypoint/publisher.py` (facade), `event_driven/services/forwarding.py`, `event_driven/domain/forwarding.py` | `sincpro-framework-domain-events` | `docs/application_components/events.md` |
| Brokers (Kafka/RabbitMQ/Redis/NATS) | `event_driven/adapters/faststream/`, `entrypoints/adapters/queue/` | `sincpro-framework-domain-events` | `docs/application_components/brokers.md` |
| Cache + idempotency | `data_layer/caching/` | `sincpro-framework-caching` | `docs/application_components/reliability/cache-idempotency.md` |
| Traces / errors / logs / metrics | `observability/` | `sincpro-framework-observability` | `docs/observability/` |
| Entrypoints (REST/FastAPI/RPC/gRPC/MCP/queue) | `entrypoints/` | `sincpro-framework-entrypoints` | `docs/entrypoints/` |
| Liveness and readiness probes — checks by name, each bounded in time, `/healthz` + `/readyz`, gRPC health (`gateway.readiness`, `ReadinessChecks`, `ReadinessReport`, `NotReady`) | `entrypoints/services/readiness.py`, `entrypoints/domain/readiness.py` | `sincpro-framework-entrypoints` | `docs/entrypoints/readiness.md` |
| A program on the customer's machine: installer, window, updates and going back, copies and migrations at the start, tests of the packed program (`DesktopApplication`, `DesktopDatabase`, `desktop_folders`, `desktop_program`, `python -m sincpro_framework.entrypoints.desktop`) | `entrypoints/desktop/` | `sincpro-framework-desktop` | `docs/entrypoints/desktop.md` |
| Bounded contexts across services | `remote_execution/` | `sincpro-framework-entrypoints` | `docs/entrypoints/remote-contexts.md` |
| Introspection (registries of a built bus) | `introspection/` | `sincpro-framework-entrypoints` | `docs/entrypoints/README.md` |
| Architecture map, its view by priority and agent review (`architecture_of`, `architecture_view`, `architecture_markdown`, `export_architecture_view`, `architecture_review`, `focused`, `composition_of`, `export_architecture`, `entrypoints architecture [--view] [--format] [--out] [--review] [--full] [--context]`) | `entrypoints/services/architecture.py`, `entrypoints/services/architecture_view.py` | `sincpro-framework-entrypoints` | `docs/application_components/architecture-map.md` |
| Auth (permissions, providers) | `plugins/auth/` | `sincpro-framework-auth` | `docs/application_components/identity/README.md` |
| Crons | `entrypoints/adapters/cron/` | `sincpro-framework-operations` | `docs/entrypoints/cron.md` |
| Migrations across contexts | `data_layer/migrations/` | `sincpro-framework-operations` | `docs/core/persistence/migrations.md` |
| Data analysis (Arrow/pandas/polars/DuckDB) | `data_layer/data_analysis/` | `sincpro-framework-analytics` | `docs/application_components/analytics.md` |
| Runtime use cases (source on the bus) | `plugins/runtime_use_cases/` | `sincpro-framework-analytics` | `docs/application_components/runtime-use-cases.md` |
| Extensions of an entity you do not own | `ddd/entity/extensions.py`, `data_layer/orm/sqlalchemy/services/extension_*.py` | `sincpro-framework-extensions` | `docs/core/persistence/extensions.md`, `docs/core/persistence/extensions.md` |
| System shapes (one DB / DB per context / facts as state) | — | `sincpro-framework-persistence`, `sincpro-framework-domain-events` | `docs/core/persistence/README.md` |
| Test environment: datasets, executions, monkey patches, generated clients | `test_environment/` | `sincpro-framework-testing` | `docs/application_components/test-environment.md` |
| Testing utilities | `test_environment/unit/` | [testing.md](testing.md) | `docs/application_components/operate.md` |
