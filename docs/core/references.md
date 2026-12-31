# References

This page has two parts. [References to records](#references-to-records) specifies `EntityRef`,
the framework's way to name a record of any bounded context. [Industry sources](#bibliography)
is the bibliography the documentation relies on: the books, patterns and specifications each
component builds on, with the component that relates to each.

## References to records

An entity reference identifies a record by bounded context, model and record identity. Use a
reference when a payment, conversation or integration needs to name a record without holding
an in-process object or importing the owning context's persistence implementation.

### What survives a process boundary?

A Python object points to memory in the current process. An invoice reference gives a second
process enough identity to ask Billing about the invoice later. The answer can change between
creation and resolution of the reference. Store a snapshot as well when the historical value
itself is part of a business fact.

Construct a reference with `EntityRef.of(record)` when that record's model is known to the
resolver. Resolve it through `EntityRefs` and the target's registered read operation. The
target context preserves ownership of visibility, authorization and its response shape. A
reference held in another context is an identifier. It does not grant read access to its
target.

A record a module [extends](persistence/extensions.md) is referred to by the class it was read as,
`stock.MoveDelivery:0192…`. It resolves through the `Get` of that class or, when its context
registers none, through the one of the entity the module extends. That one has to find a record by
the same field (`DEFAULT_GET_ID`), and no other entity may have a module with a class of that name:
otherwise the context registers the `Get` of the module's class.

Before publishing a reference in an event or contract, check whether the recipient knows that
model identity and can represent an unresolved or inaccessible target. Keep identity stable
when changing an internal table or adapter.

[Reference implementation](../../sincpro_framework/ddd/references/) ·
[Domain model](domain.md) · [Cross-context calls](../entrypoints/remote-contexts.md)

<a id="bibliography"></a>

## Industry sources

Each component page names the engineering concept it implements and links its canonical source.
This list collects those sources in one place. The right column says where the idea appears in
Sincpro; the component page explains where Sincpro follows the source and where it departs from
it.

### Domain-Driven Design and architecture

| Source | Where it shows in Sincpro |
|---|---|
| Eric Evans, [*Domain-Driven Design*](https://www.domainlanguage.com/ddd/) (2003), and the [DDD Reference](https://www.domainlanguage.com/ddd/reference/) | Each bounded context is one `BoundedContext`; entities, aggregates, value objects and repositories in the [domain model](domain.md); the context map behind [remote bounded contexts](../entrypoints/remote-contexts.md). |
| Vaughn Vernon, [*Implementing Domain-Driven Design*](https://www.informit.com/store/implementing-domain-driven-design-9780321834577) (2013) | Aggregates as consistency boundaries saved in one [transaction](persistence/transactions.md); domain events recorded by the aggregate ([events](../application_components/events.md)). |
| Martin Fowler, [Bounded Context](https://martinfowler.com/bliki/BoundedContext.html), [DDD Aggregate](https://martinfowler.com/bliki/DDD_Aggregate.html), [Value Object](https://martinfowler.com/bliki/ValueObject.html) | The vocabulary of the [Core](README.md) and the [application architecture](application-architecture.md). |
| Alistair Cockburn, [Hexagonal Architecture](https://alistair.cockburn.us/hexagonal-architecture/) | Domain and use cases at the center; [entrypoints](../entrypoints/README.md) drive them and adapters behind ports are driven by them ([composition](composition.md)). |
| Martin Fowler, [MonolithFirst](https://martinfowler.com/bliki/MonolithFirst.html) | Every context starts in one process and moves to its own host through configuration ([deploy a service](../entrypoints/deployment.md)). |
| Martin Fowler, [Blue Green Deployment](https://martinfowler.com/bliki/BlueGreenDeployment.html); Erlang, [code loading](https://www.erlang.org/doc/system/code_loading.html) | A generation of the bus is built beside the one that answers and takes its place in one step ([use cases loaded while the service runs](../application_components/runtime-use-cases.md)). |
| Gregor Hohpe and Bobby Woolf, [Process Manager](https://www.enterpriseintegrationpatterns.com/patterns/messaging/ProcessManager.html) | One place knows the order of the steps and how far each run got ([pipelines](../application_components/pipelines.md)). |
| Neal Ford, Rebecca Parsons, Patrick Kua and Pramod Sadalage, [*Building Evolutionary Architectures*](https://evolutionaryarchitecture.com/) | Architecture fitness functions: the [architecture map](../application_components/architecture-map.md) a build stores and diffs. |
| Mark O. Hill, [Diversity and Evenness: A Unifying Notation and Its Consequences](https://doi.org/10.2307/1934352) (1973) | The effective number of patterns, `exp(H)`, the [architecture map](../application_components/architecture-map.md) scores each design question by. |
| Martin Fowler, [Tolerant Reader](https://martinfowler.com/bliki/TolerantReader.html) | A DTO from another release is fitted, not version-compared: unknown fields are ignored and only what does not fit fails ([remote bounded contexts](../entrypoints/remote-contexts.md)). |

### Enterprise application patterns

| Source | Where it shows in Sincpro |
|---|---|
| Martin Fowler, [*Patterns of Enterprise Application Architecture*](https://martinfowler.com/eaaCatalog/) (2002) | The catalog the persistence layer follows. |
| [Service Layer](https://martinfowler.com/eaaCatalog/serviceLayer.html) | `Feature` and `ApplicationService` as the application boundary ([use cases](features.md)). |
| [Gateway](https://martinfowler.com/eaaCatalog/gateway.html) | The generated client of a service, the one object that knows how it is reached ([Python client](../entrypoints/python-client.md)). |
| [Remote Facade](https://martinfowler.com/eaaCatalog/remoteFacade.html) | A route translates a request into a use case and adds no rule ([REST](../entrypoints/rest.md)). |
| [Unit of Work](https://martinfowler.com/eaaCatalog/unitOfWork.html) | The transaction a use case opens and the writes that commit together ([transactions](persistence/transactions.md)). |
| [Repository](https://martinfowler.com/eaaCatalog/repository.html), [Data Mapper](https://martinfowler.com/eaaCatalog/dataMapper.html) | Repository contracts over entities mapped by the SQLAlchemy adapter ([persistence](persistence/README.md)). |
| [Class Table Inheritance](https://martinfowler.com/eaaCatalog/classTableInheritance.html), [Single Table Inheritance](https://martinfowler.com/eaaCatalog/singleTableInheritance.html), [Serialized LOB](https://martinfowler.com/eaaCatalog/serializedLOB.html) | The three ways in which a module stores the fields it adds to an entity it does not own ([extensions](persistence/extensions.md)). |
| [Metadata Mapping](https://martinfowler.com/eaaCatalog/metadataMapping.html) | A context described from what is registered, read by every gateway and client ([introspection](introspection.md)). |
| [Query Object](https://martinfowler.com/eaaCatalog/queryObject.html) | `Criteria` as the typed question a repository answers ([criteria](persistence/criteria.md)). |
| [Optimistic Offline Lock](https://martinfowler.com/eaaCatalog/optimisticOfflineLock.html) | Aggregate versions and draft versions that detect a stale write ([transactions](persistence/transactions.md), [drafts](../application_components/drafts.md)). |
| [Pessimistic Offline Lock](https://martinfowler.com/eaaCatalog/pessimisticOfflineLock.html); PostgreSQL, [transaction isolation](https://www.postgresql.org/docs/current/transaction-iso.html) | `for_update` and `Isolation`: the row that is taken before it is read, and what a transaction sees of the others ([transactions](persistence/transactions.md)). |
| Martin Fowler, [Reporting Database](https://martinfowler.com/bliki/ReportingDatabase.html); Apache [Arrow](https://arrow.apache.org/overview/) and [Parquet](https://parquet.apache.org/docs/overview/) | What was read is held by column and handed on with its types, and history goes to another database ([analysis and exports](../application_components/analytics.md)). |
| Martin Fowler, [Contextual Validation](https://martinfowler.com/bliki/ContextualValidation.html) and [Replacing Throwing Exceptions with Notification in Validations](https://martinfowler.com/articles/replaceThrowWithNotification.html) | The rules of an entity are asked by the save and not by each assignment, and all that are broken are told at once ([rules](persistence/rules.md)). |
| [Money](https://martinfowler.com/eaaCatalog/money.html) | Amount and currency as one value with explicit rounding ([money](money.md)). |
| [Domain Event](https://martinfowler.com/eaaDev/DomainEvent.html), [Event Sourcing](https://martinfowler.com/eaaDev/EventSourcing.html) | `DomainEvent` stored per bounded context and `EventSourcedMixin` ([events](../application_components/events.md)). |
| Pramod Sadalage and Martin Fowler, [Evolutionary Database Design](https://martinfowler.com/articles/evodb.html); [Parallel Change](https://martinfowler.com/bliki/ParallelChange.html) | The steps that each context stores with its code, and a change in two releases when two versions run at once ([migrations](persistence/migrations.md)). |
| [SQLAlchemy Session](https://docs.sqlalchemy.org/en/20/orm/session_basics.html), [Alembic](https://alembic.sqlalchemy.org/) | The SQL adapter's unit of work and the migration engine for SQL stores ([migrations](persistence/migrations.md)). |

### Messaging and integration

| Source | Where it shows in Sincpro |
|---|---|
| Gregor Hohpe and Bobby Woolf, [*Enterprise Integration Patterns*](https://www.enterpriseintegrationpatterns.com/) (2003) | The vocabulary of [events](../application_components/events.md), [brokers](../application_components/brokers.md) and the [queue entrypoint](../entrypoints/queue.md). |
| [Event Message](https://www.enterpriseintegrationpatterns.com/patterns/messaging/EventMessage.html), [Command Message](https://www.enterpriseintegrationpatterns.com/patterns/messaging/CommandMessage.html) | A published `DomainEvent` versus a DTO bound to a queue channel. |
| [Publish-Subscribe Channel](https://www.enterpriseintegrationpatterns.com/patterns/messaging/PublishSubscribeChannel.html) | `Publisher` and `Subscriber`: every context that registers an event's name hears it. |
| [Idempotent Receiver](https://www.enterpriseintegrationpatterns.com/patterns/messaging/IdempotentReceiver.html) | The queue inbox that marks a delivery once ([queue](../entrypoints/queue.md)). |
| [Dead Letter Channel](https://www.enterpriseintegrationpatterns.com/patterns/messaging/DeadLetterChannel.html) | Settlement of a delivery that keeps failing ([queue](../entrypoints/queue.md)). |
| [Correlation Identifier](https://www.enterpriseintegrationpatterns.com/patterns/messaging/CorrelationIdentifier.html) | `correlation_id` and `causation_id` of the [execution identity](execution.md). |
| [Process Manager](https://www.enterpriseintegrationpatterns.com/patterns/messaging/ProcessManager.html) | Server-run step sequences in [pipelines](../application_components/pipelines.md). |
| Chris Richardson, [Transactional Outbox](https://microservices.io/patterns/data/transactional-outbox.html), [Polling Publisher](https://microservices.io/patterns/data/polling-publisher.html) | Events stored with the aggregate, published on commit and redelivered by `PublishOnCommit.redeliver` ([events](../application_components/events.md)). |
| Chris Richardson, [Idempotent Consumer](https://microservices.io/patterns/communication-style/idempotent-consumer.html) | Consumers deduplicate by event id; the inbox and [idempotency](../application_components/reliability/idempotency.md). |
| [CloudEvents](https://cloudevents.io/) ([specification](https://github.com/cloudevents/spec/blob/main/cloudevents/spec.md)) | The binary-mode envelope the queue wire reads and writes in message headers. |
| [AsyncAPI](https://www.asyncapi.com/docs/reference/specification/latest) | The AsyncAPI 3.0 document `QueueGateway.asyncapi()` answers for its subscriptions. |
| PostgreSQL, [locking clause `FOR UPDATE ... SKIP LOCKED`](https://www.postgresql.org/docs/current/sql-select.html#SQL-FOR-UPDATE-SHARE) | Replicas running redelivery never claim the same stored event. |

### Testing

| Source | Where it shows in Sincpro |
|---|---|
| ASQ, [Plan-Do-Check-Act cycle](https://asq.org/quality-resources/pdca-cycle) | The cycle of each test run ([test environment](../application_components/test-environment.md)). |
| Martin Fowler, [Test Double](https://martinfowler.com/bliki/TestDouble.html) | `MonkeyPatch`: one method of one dependency, for one test ([test environment](../application_components/test-environment.md)). |

### Wires and contracts

| Source | Where it shows in Sincpro |
|---|---|
| [RFC 9110](https://www.rfc-editor.org/rfc/rfc9110), HTTP Semantics | What a method and a status mean on the [REST gateway](../entrypoints/rest.md). |
| [OpenAPI 3.1.0](https://spec.openapis.org/oas/v3.1.0) | The document the [REST gateway](../entrypoints/rest.md) publishes ([contracts](../entrypoints/contracts.md)). |
| [JSON-RPC 2.0](https://www.jsonrpc.org/specification), [OpenRPC](https://spec.open-rpc.org/) | The [JSON-RPC gateway](../entrypoints/rpc.md) and its discovery document. |
| [gRPC](https://grpc.io/docs/), [error model](https://grpc.io/docs/guides/error/), [health checking](https://grpc.io/docs/guides/health-checking/), [reflection](https://grpc.io/docs/guides/reflection/) | The [gRPC gateway](../entrypoints/grpc.md), its `google.rpc.Status` errors and `grpc.health.v1.Health`; the transport of [remote contexts](../entrypoints/remote-contexts.md). |
| [Model Context Protocol specification](https://modelcontextprotocol.io/specification) | Tools, resources and structured results of the [MCP gateway](../entrypoints/mcp.md). |
| [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457), Problem Details for HTTP APIs | The `application/problem+json` body every HTTP failure answers with ([failures](failures.md)). |
| Google, [resource-oriented design](https://google.aip.dev/121) and [custom methods](https://google.aip.dev/136); [RFC 5789](https://www.rfc-editor.org/rfc/rfc5789), `PATCH` | The route each operation of a component takes under its base ([REST resources](../entrypoints/resources.md)). |
| Google, [change validation](https://google.aip.dev/163); Kubernetes, [dry run](https://kubernetes.io/docs/reference/using-api/api-concepts/#dry-run) | One field of the request asks for the answer without the effect ([preview a command](../application_components/dry-run.md)). |
| RFC 9110, [`If-Match`](https://www.rfc-editor.org/rfc/rfc9110#name-if-match) | Whoever saves says the version they read ([drafts](../application_components/drafts.md)). |
| [Server-sent events](https://html.spec.whatwg.org/multipage/server-sent-events.html) (WHATWG HTML) | The `/changes` stream of change notices ([live changes](../entrypoints/changes.md)). |
| [The Idempotency-Key HTTP header](https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/) (IETF draft) | The request key REST hands to [idempotency](../application_components/reliability/idempotency.md). |
| [RFC 9562](https://www.rfc-editor.org/rfc/rfc9562), UUID version 7 | Time-ordered entity and event identifiers ([domain model](domain.md)). |
| Martin Fowler, [Contract Test](https://martinfowler.com/bliki/ContractTest.html) and [Consumer-Driven Contracts](https://martinfowler.com/articles/consumerDrivenContracts.html) | `HostedBoundedContextContract`, `QueueContract` and the adapter contracts ([verify a composed service](../application_components/operate.md)). |

### Identity

| Source | Where it shows in Sincpro |
|---|---|
| Jerome Saltzer and Michael Schroeder, [The Protection of Information in Computer Systems](https://web.mit.edu/Saltzer/www/publications/protection/) (1975); OWASP, [Broken access control](https://owasp.org/Top10/A01_2021-Broken_Access_Control/) | What is asked for is written on the use case, and is checked whatever way it was reached ([access control](../application_components/identity/README.md)). |
| NIST, [Role Based Access Control](https://csrc.nist.gov/projects/role-based-access-control) and [Attribute Based Access Control](https://csrc.nist.gov/pubs/sp/800/162/upd2/final); OWASP, [Proactive Controls](https://owasp.org/www-project-proactive-controls/) | Roles that contain others, roles that nobody holds together, rules over what is asked, and an application with no more than it was allowed ([roles and permissions](../application_components/identity/grants.md)). |
| Martin Fowler, [Server Session State](https://martinfowler.com/eaaCatalog/serverSessionState.html) and [Client Session State](https://martinfowler.com/eaaCatalog/clientSessionState.html); OWASP, [Session management](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html) | A session in the store with two ends, and a client that holds its identifier ([sessions](../application_components/identity/sessions.md)). |
| OWASP, [Password storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html) and [Authentication](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html); [RFC 6238](https://www.rfc-editor.org/rfc/rfc6238), time-based codes | A slow hash, one answer whatever failed, a lock, and a second factor ([accounts](../application_components/identity/accounts.md)). |
| [RFC 7519](https://www.rfc-editor.org/rfc/rfc7519) JWT, [RFC 7662](https://www.rfc-editor.org/rfc/rfc7662) introspection, [RFC 9449](https://www.rfc-editor.org/rfc/rfc9449) DPoP, [RFC 8705](https://www.rfc-editor.org/rfc/rfc8705) certificates, [RFC 9470](https://www.rfc-editor.org/rfc/rfc9470) step-up, [OpenID Connect Back-Channel Logout](https://openid.net/specs/openid-connect-backchannel-1_0.html) | The providers that verify who is calling ([authentication](../application_components/identity/authentication.md)). |
| [RFC 9728](https://www.rfc-editor.org/rfc/rfc9728), OAuth 2.0 Protected Resource Metadata | What a service publishes, and names in a 401, for a client to find who gives its tokens ([authentication](../application_components/identity/authentication.md)). |
| [RFC 6749](https://www.rfc-editor.org/rfc/rfc6749) OAuth 2.0 and the [OAuth 2.1 draft](https://datatracker.ietf.org/doc/draft-ietf-oauth-v2-1/), [RFC 7636](https://www.rfc-editor.org/rfc/rfc7636) PKCE, [RFC 7591](https://www.rfc-editor.org/rfc/rfc7591) dynamic registration, [RFC 7009](https://www.rfc-editor.org/rfc/rfc7009) revocation, [RFC 8414](https://www.rfc-editor.org/rfc/rfc8414) server metadata, [RFC 8707](https://www.rfc-editor.org/rfc/rfc8707) resource indicators | An application of somebody else that acts for a user ([authorization server](../application_components/identity/authorization-server.md)). |
| [RFC 8693](https://www.rfc-editor.org/rfc/rfc8693) token exchange, [RFC 8628](https://www.rfc-editor.org/rfc/rfc8628) device authorization | The token a service presents: its own, of who is calling, or of somebody who accepted on their phone ([outgoing calls](../application_components/identity/oauth-client.md)). |
| [RFC 9700](https://www.rfc-editor.org/rfc/rfc9700), best practice for OAuth security; Auth0, [tokens and organizations](https://auth0.com/docs/manage-users/organizations/using-tokens) | What a refresh token used again gets, and a token that holds in one company ([how to choose](../application_components/identity/choosing.md)). |

### Files

| Source | Where it shows in Sincpro |
|---|---|
| Amazon, [S3](https://aws.amazon.com/s3/) and its [presigned URLs](https://docs.aws.amazon.com/AmazonS3/latest/userguide/ShareObjectPreSignedURL.html); W3C, [Good Practices for Capability URLs](https://www.w3.org/TR/capability-urls/) | Objects by key, and links with a time and a number of uses ([files](../application_components/object-storage.md)). |
| WHATWG, [MIME Sniffing](https://mimesniff.spec.whatwg.org/); OWASP, [File upload](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html) | An upload is judged by its first bytes and its size, before it is stored ([files](../application_components/object-storage.md)). |

### Reliability and operations

| Source | Where it shows in Sincpro |
|---|---|
| Michael Nygard, [*Release It!* 2nd ed.](https://pragprog.com/titles/mnee2/release-it-second-edition/) (2018) | Integration points, timeouts and circuit breakers behind the [reliability components](../application_components/README.md). |
| Martin Fowler, [Circuit Breaker](https://martinfowler.com/bliki/CircuitBreaker.html); Chris Richardson, [Circuit Breaker](https://microservices.io/patterns/reliability/circuit-breaker.html) | `CircuitBreaker` and `hosted_by(..., circuit_breaker=...)` ([circuit breakers](../application_components/reliability/circuit-breaker.md)). |
| [RFC 5861](https://www.rfc-editor.org/rfc/rfc5861), stale-while-revalidate and stale-if-error; Azure, [Cache aside](https://learn.microsoft.com/en-us/azure/architecture/patterns/cache-aside); Vattani, Chierichetti and Lowenstein, [Optimal Probabilistic Cache Stampede Prevention](https://doi.org/10.14778/2757807.2757813) (2015) | The old answer served while one caller computes the next, or while the source is down, and the early recomputation ([cache](../application_components/reliability/cache.md)). |
| Amazon Builders' Library, [Making retries safe with idempotent APIs](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/) | The key of a request, and the answer replayed to a retry ([idempotency](../application_components/reliability/idempotency.md)). |
| Martin Kleppmann, [How to do distributed locking](https://martin.kleppmann.com/2016/02/08/how-to-do-distributed-locking.html) (2016) | The fencing number of each holder of a [lease](../application_components/reliability/leases.md). |
| Stripe, [Scaling your API with rate limiters](https://stripe.com/blog/rate-limiters); [RFC 6585](https://www.rfc-editor.org/rfc/rfc6585), status 429 | The token bucket behind `RateLimiter` and what a refused caller is told ([rate limits](../application_components/reliability/rate-limits.md)). |
| Cary Gray and David Cheriton, [Leases: an efficient fault-tolerant mechanism for distributed file cache consistency](https://doi.org/10.1145/74851.74870) (SOSP 1989) | Time-bounded ownership of a key ([leases](../application_components/reliability/leases.md)). |
| [The Twelve-Factor App](https://12factor.net/) | Configuration in the environment, `APP_RELEASE` as the release identity, disposable processes ([settings](settings.md), [deploy a service](../entrypoints/deployment.md)). |
| POSIX, [crontab](https://pubs.opengroup.org/onlinepubs/9799919799/utilities/crontab.html); Kubernetes, [CronJob](https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/) | The five fields of a schedule, and what a tick does when the last run goes on or nobody was there ([cron](../entrypoints/cron.md)). |
| Kubernetes, [liveness, readiness and startup probes](https://kubernetes.io/docs/concepts/configuration/liveness-readiness-startup-probes/); Chris Richardson, [Health Check API](https://microservices.io/patterns/observability/health-check-api.html) | `/healthz` and `/readyz` ([readiness](../entrypoints/readiness.md)). |
| Amazon Builders' Library, [Implementing health checks](https://aws.amazon.com/builders-library/implementing-health-checks/) | Which dependencies a readiness check should ask ([readiness](../entrypoints/readiness.md)). |

### Observability and context

| Source | Where it shows in Sincpro |
|---|---|
| [OpenTelemetry](https://opentelemetry.io/docs/), [context propagation](https://opentelemetry.io/docs/concepts/context-propagation/), [service resource attributes](https://opentelemetry.io/docs/specs/semconv/resource/#service) | Spans, metrics and logs per execution; `service.name` and `service.version` derived from `APP_RELEASE` ([observability](../application_components/observability.md)). |
| W3C [Trace Context](https://www.w3.org/TR/trace-context/) and [Baggage](https://www.w3.org/TR/baggage/) | `traceparent` and `baggage` carried with the `sincpro-context` header across processes and brokers ([execution context](context.md#propagation)). |
| Chris Richardson, [Distributed Tracing](https://microservices.io/patterns/observability/distributed-tracing.html) | One trace across nested use cases, queues and remote contexts ([execution signals](signals.md)). |
| Prometheus, [metric and label naming](https://prometheus.io/docs/practices/naming/); Google, [Monitoring Distributed Systems](https://sre.google/sre-book/monitoring-distributed-systems/) | A label has few values, and what is of one run goes on its span; calls, failures and durations of every use case ([measure a use case](../application_components/metrics.md)). |
| Sentry, [releases](https://docs.sentry.io/product/releases/) | The GlitchTip/Sentry release taken verbatim from `APP_RELEASE`. |
| Python, [`contextvars`](https://docs.python.org/3/library/contextvars.html) | The binding of the current execution context ([execution context](context.md)). |
