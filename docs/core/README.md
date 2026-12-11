# Core

The Core defines the language of the application and the execution contract. DDD identifies
where business decisions belong. The bus delivers typed work to the appropriate application
handler. Context supplies scoped execution facts. Persistence defines how domain state is
mapped, queried and committed.

| Concern | Owns | Specification |
|---|---|---|
| Domain | Entities, aggregates, value objects, events and model metadata | [Domain model](domain.md), [references](references.md), [language](language.md) |
| Application execution | DTO registration, Feature dispatch and ApplicationService orchestration | [Use cases](features.md), [execution](execution.md) |
| Execution scope | Context propagation, providers, concurrency context and store selection | [Context](context.md), [async callers](async.md) |
| Extension points | Dependency injection, interceptors, replacement and execution observations | [Composition](composition.md), [interceptors](interceptors.md), [execution signals](signals.md) |
| Failure | Failure taxonomy, translation and handler scope | [Failures](failures.md) |
| Settings | Typed configuration, sources, cascade and secret values | [Settings](settings.md) |
| Persistence | Repository contracts, unit of work, model mapping and Criteria | [Persistence](persistence/README.md) |

A service can call its bus as Python code. Add an [application component](../application_components/README.md)
for repeated behavior across operations, or an [entrypoint](../entrypoints/README.md) when the
service needs to meet a caller or a trigger outside the process.
