# Public names

Every name a project may import, by the package it is imported from, and what it is in one line: the
first sentence of its own docstring. `make public-names` writes this page from the code.

A name that is not here is the framework's own business and may change with any version. The page of
each component says how its names are used: [every page](README.md#every-page).

## `sincpro_framework`

| Name | What it is |
|---|---|
| `ApplicationService` | Second layer of the framework, orchestration of features. |
| `CallNext` | What an interceptor calls with the Command to go on: the next one, or the handler. |
| `ClientError` | The caller's: what it sent is wrong — a request that does not validate, a criteria that cannot be answered, a record that is not there, missing credentials. |
| `DataTransferObject` | What travels between layers — a Command, an answer, a message, a configuration: its fields are validated as they come in, and it is written to JSON and read back whole. |
| `DryRunnable` | A Command that may be run dry: `dry_run=True` answers what it would do, and does nothing. |
| `ExternalServiceError` | Something this call depends on failed — a database, a broker, a store, another service. |
| `FailureKind` | What a failure is, whatever the wire — each wire answers it with its own code, so a client of any of them tells the same things apart. `INVALID`, `UNAUTHENTICATED`, `PERMISSION_DENIED`, `NOT_FOUND`, `CONFLICT`, `IN_PROGRESS`, `KEY_REUSED`, `DOMAIN`, `EXHAUSTED`, `UNAVAILABLE`, `UNKNOWN_OUTCOME`, `INTERNAL` |
| `Feature` | Feature is the first layer of the framework, it is the main abstraction to execute a business logic. |
| `FrameworkError` | Everything the framework raises on purpose. |
| `ImmutableDataTransferObject` | A `DataTransferObject` that never changes once it is built: assigning to a field is an error, two with the same values are equal, and one is a dictionary's key or a member of a set. |
| `Interceptor` | An interceptor written as a class — its dependencies injected as a Feature's are, `self.<name>`, and typed by the bounded context's own base: |
| `NextStep` | What a caller — a person, a client, an agent — does after a failure. `FIX_REQUEST`, `AUTHENTICATE`, `ASK_FOR_ACCESS`, `DO_NOT_RETRY`, `REFRESH_AND_RETRY`, `RETRY_LATER`, `VERIFY_THEN_RETRY` |
| `OutcomeUnknownError` | The call was sent and no answer came back: it may have run. |
| `Preview` | What a dry run answers: what would be done, as a person reads it, and whatever a screen shows beside it. |
| `Problem` | One failure, as every wire tells it — as JSON, `retry_after` is a number of seconds, as the `Retry-After` header says it. |
| `ProgrammingError` | The developer's: the code or its configuration uses the framework against its contract — a DTO registered twice, an extension that cannot work, a write where none is allowed. |
| `ReadOnly` | A Command that only reads: every wire publishes it as a read — REST may bind it as `GET`, MCP marks it read-only, JSON-RPC idempotent, the metamodel a `query` — and no `Idempotency-Key` is asked for it. |
| `ServiceUnavailableError` | The dependency did not answer — down, unreachable, past a bound — so the call did not run. |
| `UseFramework` | One bounded context's bus — where its use cases are registered, its dependencies wired, and it is called. |
| `cache` | The service's cache: the process's store for the cache, else memory. |
| `idempotency` | The service's idempotency: the process's store for idempotency, else memory. |
| `logger` | The framework's own logger; a use case has its bus's, `self.logger`. |
| `problem_of` | The problem every wire answers `error` with. |

## `sincpro_framework.aio`

| Name | What it is |
|---|---|
| `AsyncBus` | Async facade over a sync bus. |

## `sincpro_framework.bus_pipeline.incomes`

| Name | What it is |
|---|---|
| `ExecutionStarted` | A use case that began — what it was handed, where, in which flow, before it runs. |

## `sincpro_framework.bus_pipeline.incomes.listeners`

| Name | What it is |
|---|---|
| `start_listeners` | The starts of every bus of this process. |

## `sincpro_framework.bus_pipeline.interceptors`

| Name | What it is |
|---|---|
| `CallNext` | What an interceptor calls with the Command to go on: the next one, or the handler. |
| `Interceptor` | An interceptor written as a class — its dependencies injected as a Feature's are, `self.<name>`, and typed by the bounded context's own base: |

## `sincpro_framework.bus_pipeline.outcomes`

| Name | What it is |
|---|---|
| `ExecutionCompleted` | A use case that answered — what it was handed, what it gave, where, in which flow. |
| `ExecutionFailed` | An exception that escaped a call — what failed, where, in which flow, and why. |

## `sincpro_framework.bus_pipeline.outcomes.listeners`

| Name | What it is |
|---|---|
| `completion_listeners` | The completions of every bus of this process. |
| `failure_listeners` | The failures of every bus of this process. |

## `sincpro_framework.common.changes`

| Name | What it is |
|---|---|
| `can_change_inside` | Whether `value` may be the same object later and not the same value: a dict, a list, a set, an array, a model, a dataclass — any object that compares by value —, and a tuple or a frozenset that holds one. |
| `differs` | Whether `value` is no longer what `before`, the copy taken of it, says it was. |

## `sincpro_framework.common.failures`

| Name | What it is |
|---|---|
| `DEFAULT_RETRY_AFTER` | How long a caller waits to send again what may succeed, when the error does not say. |
| `FieldError` | One field the request got wrong — `pointer` addresses it in the DTO (`#/total`); `rule` names the rule that refused it (`Sale.delivery_when_confirmed`) when one did, so a client and an agent react to the rule and not to its words. |
| `GUIDANCE_OF` | Why, in words, by language — read in the call's (`ContextKey.LANG`, else the first language the caller prefers), else the default; an error's own `guidance` replaces it. |
| `HTTP_STATUS_OF` | The HTTP status of each kind — the one REST answers, and any route of a project's own. |
| `NEXT_STEP_OF` | What a caller does after each kind of failure — the default an error may change. |
| `NextStep` | What a caller — a person, a client, an agent — does after a failure. `FIX_REQUEST`, `AUTHENTICATE`, `ASK_FOR_ACCESS`, `DO_NOT_RETRY`, `REFRESH_AND_RETRY`, `RETRY_LATER`, `VERIFY_THEN_RETRY` |
| `PERMANENT` | The kinds that fail the same way on every attempt: a queue consumer dead-letters them, the forwarding sets them aside at the first failure — trying again only blocks what comes after. |
| `Problem` | One failure, as every wire tells it — as JSON, `retry_after` is a number of seconds, as the `Retry-After` header says it. |
| `RETRYABLE` | The kinds a caller retries as they are, after a delay (`retry_after`). |
| `TITLE_OF` | The title of each kind of failure, by language — read in the call's (`ContextKey.LANG`), else the default. |
| `TRACE_ID` | Where the bus that reported a failure leaves, on its error, the trace it failed in. |
| `backoff` | How long to wait before running again a call that failed on attempt `attempt`: what the failure declared, as it is — nothing when it declared nothing — and on top a wait of its own, a second `factor` times longer each attempt; never longer than `longest`. |
| `declared_retry_after` | What the error itself asks a caller to wait — `None` when it asks nothing that reads as a wait. |
| `failure_reason` | The stable, UPPER_SNAKE reason a client switches on: the error's class when the caller may read the error (`InvoiceNotFound` → `INVOICE_NOT_FOUND`), the kind otherwise — the class of an inside failure (`OperationalError`) says what runs inside, which is not the caller's. |
| `is_fault` | Whether a failure is a problem of the service — a bug, a service down, an outcome nobody knows — or an answer the caller was meant to get: what something not found, refused or invalid is. |
| `json_safe_validation_errors` | Pydantic puts the raw exception in ctx.error for value_error types (any ValueObject validate_fn that rejects input). json.dumps on that raises, so the error envelope would crash the host instead of returning an invalid-params status. |
| `pointer` | A validation error's location as a JSON pointer into the DTO (RFC 6901) — where the value came from (`body`, `query`, …) dropped, `~` and `/` escaped. |
| `problem_of` | The problem every wire answers `error` with. |
| `refined_failure_kind` | The kind every wire answers a failure with: what the error declares (`failure_kind` on its class — every base of `sincpro_framework.exceptions` declares one), a request that did not validate as its DTO, and a crash for anything else. |
| `retry_after` | How long a caller waits before retrying — `None` when retrying as it is will not help: what the error declares (`declared_retry_after`), a second when it declares nothing. |
| `said_to_the_caller` | What of a failure a client is allowed to read. |

## `sincpro_framework.common.ids`

| Name | What it is |
|---|---|
| `moment_of` | When a UUID v7 was minted, read off its leading 48 bits; `None` for an id that is not one — a project's own format, a UUID v4. |
| `new_entity_id` | A fresh UUID v7 as 32 hex characters — what an entity, an event or an execution gets when nobody passes one. |
| `uuid7` | A time-ordered UUID (RFC 9562 version 7), by hand — what `uuid7` is before Python 3.14. |

## `sincpro_framework.common.naming`

| Name | What it is |
|---|---|
| `definition_names` | How pydantic names a class in a schema: by its own name, and with its module before it, for when another class of that schema shares it. |
| `free_name` | `name`, or the first of `name-2`, `name-3`, … that `taken` does not hold. |
| `kebab` | A CamelCase name in kebab-case — acronyms whole; what a REST path segment is. |
| `local_name` | `name` as the context `context` knows it alone: its identity without the context. |
| `pascal` | A snake_case name in PascalCase — an inner capital is preserved. |
| `registered_name` | What a registered class is known by on every wire, in every registry and every signal. |
| `snake` | A CamelCase, kebab-case or spaced name in snake_case — acronyms whole. |
| `type_name` | A type as an annotation writes it, each class by its name alone. |
| `upper_snake` | A CamelCase name in UPPER_SNAKE — acronyms whole; what a class becomes as a `reason`. |

## `sincpro_framework.common.ordering`

| Name | What it is |
|---|---|
| `DEFAULT_SEQUENCE` | The place of what is hung on a point with none of its own. |
| `Ordered` | What `ordered` answers: the items in the order they run, and what an extension point reports about how it got there — the replacements in force, what was switched off, and the notes on what was asked and could not be done as said. |
| `Placement` | One registration on an extension point: the item, and what it says about its place. |
| `name_of` | `module.qualname` of a function or class — of its class for a callable instance. |
| `ordered` | The order `placements` run in, with `off` switched off. |
| `refused` | The error an order that cannot exist raises — a wiring mistake: `ProgrammingError`. |

## `sincpro_framework.common.scoping`

| Name | What it is |
|---|---|
| `ScopedValue` | `variable` holds `value` inside the block, and what it held before comes back when the block ends, raised or not. |

## `sincpro_framework.common.serialization`

| Name | What it is |
|---|---|
| `disposition` | A `Content-Disposition` that keeps a file's name in any language (RFC 6266): in ASCII for old clients (`header_text`, its quotes and backslashes left out), whole in UTF-8 for the rest — `kind` is `inline` to see it, `attachment` to save it. |
| `header_text` | `text` in printable ASCII: accents dropped by their decomposition, the rest left out. |
| `pack` | `value` as JSON — see `values_of`. |
| `read_values` | What `values_of` wrote, from JSON text or already parsed — each tagged `bytes` back as bytes. |
| `rebuilt` | `values` rebuilt as `of` — as they are when `of` is `None`. |
| `unpack` | What `pack` wrote, rebuilt as `of` — see `rebuilt`. |
| `values_of` | `value` as JSON values: a DTO or dataclass as its class dumps it, `bytes` tagged, a secret as what it holds, a `Decimal`, a date, a `UUID` or an enum member as JSON writes it. |

## `sincpro_framework.common.units`

| Name | What it is |
|---|---|
| `UnitInPlay` | What a store's unit of work says of itself: the thread that opened it and whether its block ended. |
| `in_a_unit_of_work` | Whether this thread runs inside a unit of work of any store whose block has not ended. |
| `units_in_play` | Every store's units of work in play in this context, the innermost last. |

## `sincpro_framework.context`

| Name | What it is |
|---|---|
| `Chain` | Where something caused sits: what directly caused it and the flow it belongs to. |
| `Context` | The context as a node of the tree sees it, at the moment it was asked for. |
| `ContextCodec` | How a context becomes bytes and comes back — the one choice between reaching any reader (`PlainCodec`) and getting the same values back as themselves (`TypedCodec`, `PickleCodec`). |
| `ContextExecutor` | A `ThreadPoolExecutor` whose every task runs in a copy of its submitter's context. |
| `ContextKey` | The context keys the framework itself reads and writes. `USER_ID`, `TENANT_ID`, `TENANT_IDS`, `EXECUTION_ID`, `CAUSATION_ID`, `CORRELATION_ID`, `LANG`, `PREFERRED_LANGS`, `TIMEZONE`, `WEEK_STARTS_ON`, `PIPELINE_CONTEXT`, `ENTITY_DRAFT_CONTEXT`, `INTERACTION_CONTEXT`, `INTERACTION_PRESENCE`, `INTERACTION_OWNERS`, `INTERACTION_INDEX`, `SKIP_CHECKS` |
| `ContextLevel` | A node's place in the tree — the layers of the architecture, outermost first. `GLOBAL`, `ROOT`, `BUS`, `ENTRYPOINT`, `APPLICATION`, `FEATURE`, `HOOK`, `SCOPE` |
| `ContextNode` | One node: its level, its own values, its parent, and what it is named after. |
| `ContextProvider` | One registered provider: the function, the keys it needs and the keys it gives — what `bus.context_provider(needs, gives)` records. |
| `ContextStore` | The port a project implements to store the context outside the process — contexts by key (`save`/`load`/`delete`/`version`), and versioned entries beside them (`save_entry`/ `get_entry`/`delete_entry`/`list_entries`) for drafts and pipeline runs. |
| `ContextThread` | A `threading.Thread` that starts in the context of whoever created it. |
| `Draft` | One stored draft: the form's values, as JSON, and the versions that guard them. |
| `DraftConflict` | A save named a version that is no longer the draft's: another tab, another device, saved in between, or the draft expired. |
| `Drafts` | The drafts of one owner — the values of `by`, read from a context. |
| `Entry` | One thing saved beside the contexts with a version: a draft, a pipeline run. |
| `EntryConflict` | A save named a version that is no longer the entry's: another writer — a tab, a device, a replica — saved in between, or the entry expired. |
| `EntrypointKind` | Which entrance opened a flow. `DIRECT`, `REST`, `RPC`, `GRPC`, `MCP`, `QUEUE`, `CRON`, `REMOTE` |
| `Execution` | One execution of a use case. |
| `FrameworkContext` | `bus.context(...)`: a scope of the bus for the block — or, with `global_scope`, what the bus publishes for every execution of its own. |
| `InMemoryContexts` | A context store in this process's memory — tests and a single worker: lost with the process, never seen by a replica. |
| `KeyValueContexts` | A context store on a `KeyValueStore` — Redis, Valkey, Memcached: every replica and every service that sets the same store reads what the others saved. |
| `Origin` | The node a value came from. |
| `Owner` | Whose something saved is — the keys that name an owner, and the owner a context names by them. |
| `PickleCodec` | Pickle, one value at a time — any picklable value round-trips as itself between processes of the same deployment; one value that cannot be written or read costs only its own key. |
| `PlainCodec` | JSON of the travelling keys — what any reader understands, at the cost of types: a datetime goes as text and comes back as text. |
| `Session` | One session: the id a client holds, what the backend keeps for it, and until when it lasts if nobody uses it again. |
| `Sessions` | The sessions of one namespace on a `KeyValueStore` — how long each lasts unused, and at most. |
| `StoreSection` | What a component saves beside the context — each a section a project may put on a store of its own (`store_context_in(store, cache=…, interactions=…)`); a section not named is saved on the one store. `CACHE`, `IDEMPOTENCY`, `DRAFTS`, `SESSIONS`, `INTERACTIONS`, `PIPELINES`, `NOTICES`, `LEASES`, `CIRCUITS`, `RATE_LIMITS`, `AUTH`, `OBJECTS` |
| `TypedCodec` | JSON validated by the project's context schema both ways — each value comes back with its type: an enum as the enum, a datetime as a datetime, a `Secret` as a `Secret`. |
| `carrying` | Every bus executed inside the block starts from `context` — what a caller that is not a bus, a cron or a worker, hands the buses it calls. |
| `context_executions` | The one `ContextExecutions` of the process — what the buses and every component beside them use. |
| `context_propagation` | The one `ContextPropagation` of the process — what every wire and every broker uses. |
| `context_scopes` | The one `ContextScopes` of the process — what the guards, the hooks and the signals use. |
| `in_context` | `function`, run in a copy of the context it was wrapped in — whichever thread calls it. |
| `requires_context` | The keys a Feature or an ApplicationService cannot run without — checked before its handler, refused with `ContextRequired` when one is missing. |
| `said_by_caller` | Whether the value of `key` is the caller's own — set by the entrypoint a wire opened, not by code, a provider or a scope. |
| `store_context_in` | Save what the context saves, for the whole process, on `store` — a `KeyValueStore` (Redis, Valkey, Memcached, DynamoDB) or a `ContextStore` built with a codec of its own. |
| `travelling` | The keys of `context` a header can carry: simple values — a `Secret` as the value it holds — the trace's plumbing left to its own headers. |
| `use_context` | The context in play. |

## `sincpro_framework.data_layer.caching`

| Name | What it is |
|---|---|
| `AlreadyInProgress` | The same key is being run elsewhere right now — try again once it completes. |
| `Cache` | A value cached by its parameters, on two tiers — see the module header for the order a call is answered in. |
| `CacheDescription` | What `CacheFacade.describe()` answers. |
| `CacheFacade` | The cache of a bounded context (`billing.cache`) or of the whole service (`cache`). |
| `CacheObserver` | The port: told every outcome, by namespace — a span, a metric, a test list. |
| `CacheOutcome` | What a `Cache` or a `QueryCaching` call did — exactly one per call, after `BYPASSED` when the process tier stood in. `HIT`, `MISS`, `STORED`, `STALE`, `COMPUTED`, `COALESCED`, `INVALIDATED`, `FALLBACK`, `BYPASSED` |
| `CachePolicy` | How `Cache` judges one cached value — one strategy per question, plus two bounds. |
| `Codec` | The port: a value to bytes and back, with a fingerprint of the shape it encodes. |
| `ConfiguredCache` | A facade's cache configured with one policy (`billing.cache.ttl(...)`): a decorator of functions, methods and coroutines, and a tool by hand — `get_or_compute(key, compute)`, `get(key)`, `set(key, value)`, `invalidate(key)`. |
| `CountingObserver` | How many times each outcome happened, per namespace — for a metrics exporter to read, or a test to assert on. |
| `Eviction` | The port: told what the process tier serves, stores and drops; answers what goes. |
| `ExternalVersion` | An ETag: the value is cached with the source's version, and holds while it is current. |
| `FailSafe` | RFC 5861's `stale-if-error`: the last good value stands in for `errors`, throttled. |
| `FailurePolicy` | The port: which failures are answered with the last good value, and for how long. |
| `Freshness` | The port: the moments of one cached value's timeline, answered without I/O. |
| `IDEMPOTENCY_KEY` | The bus context's key for a request key a transport received (REST's `Idempotency-Key`). |
| `Idempotency` | Writes run once per key on shared records — declared on a use case (`once(...)`) or around any callable (`run(...)`). |
| `IdempotencyFacade` | The idempotency of a bounded context (`billing.idempotency`) or of the whole service. |
| `IdempotencyOutcome` | What an idempotent run did with its key — exactly one per call. `CLAIMED`, `REPLAYED`, `IN_PROGRESS`, `KEY_REUSED` |
| `IdempotencyPolicy` | How `Idempotency` limits a write to once per key — how long, and per which context keys. |
| `IdempotencyRecord` | What one idempotency key holds: its state, who claimed it, and the answer once done. |
| `IdempotencyRecords` | The port: claim, read, complete and release the record under an idempotency key. |
| `IdempotentCommand` | A Command that names its own request key — checked at runtime with `isinstance`. |
| `JsonCodec` | The `Codec` on pydantic's `TypeAdapter` — JSON bytes out, validated objects back. |
| `KeyEncoder` | Writes parameters canonically and hashes them — what every key of caching and idempotency is made of. |
| `KeyReused` | The key was used before for a different payload — a new request needs a new key. |
| `KeyValueRecords` | The `IdempotencyRecords` port on a `KeyValueStore` — best effort, no transaction. |
| `Lru` | Least recently used first: the keys in serving order, the oldest let go past the bound. |
| `MetricsObserver` | One more on `instrument` per outcome, in whichever recorder the process uses. |
| `NEVER` | The moment a value with no expiry stops being fresh. |
| `NoObserver` | Nothing is observed — for a cache whose outcomes nobody looks at. |
| `Observers` | Several observers as one — each told every outcome, none able to stop the others. |
| `QueryCachePolicy` | How `QueryCaching` caches one Query's answers — flat knobs, turned into a `TimeToLive`. |
| `QueryCaching` | Query answers cached by their parameters and let go of by the aggregates they read — see the module header for what each answer carries. |
| `Raise` | Nothing is served past the value's servable life: the error is the answer. |
| `RecordState` | Where a key is: claimed and running, or completed with its answer stored. `IN_PROGRESS`, `COMPLETED` |
| `Sliding` | Fresh for `idle_for` after each time it is served, never past `at_most` after it was computed — JCache's `AccessedExpiryPolicy`. |
| `SpanObserver` | Each outcome as a `sincpro.caching` event on the current span. |
| `TimeToLive` | A fixed life from the moment a value is cached — spread, stretched stale, and recomputed early on demand; the four knobs are in the module header. |
| `Unbounded` | Nothing is ever let go of — for a tier whose keys are known and few. |
| `Unconditional` | No validator: a value is right for as long as its lifetime says. |
| `Validation` | The port: the mark a value is cached with, and whether that mark still holds. |

## `sincpro_framework.data_layer.caching.domain`

| Name | What it is |
|---|---|
| `exceptions` | What an idempotent run refuses, in its own words. |

## `sincpro_framework.data_layer.data_analysis`

| Name | What it is |
|---|---|
| `DataFrame` | Rows held by column, with one type per column, the filter they answer and whether they are all of it. |
| `QueryCache` | Reads cached as frames, by the repository's fingerprint of each, continued page by page and let go least recently used first past `max_rows`. |

## `sincpro_framework.data_layer.data_analysis.export`

| Name | What it is |
|---|---|
| `collection_from_parquet` | A Parquet answer read back as the collection it is: each row the record it was, typed by `target`, with the cursor and the count its footer carries — what a Python client holds, the same as from JSON. |
| `exported` | An export as an answer a wire streams: nothing is read until the first chunk is asked for, every page then comes from one snapshot (`_snapshot`), and each chunk is produced in the context the use case ran in. |
| `write_parquet` | Every record `criteria` matches written to `sink` as one Parquet file, a row group per page, from one snapshot; how many were written. |

## `sincpro_framework.data_layer.migrations`

| Name | What it is |
|---|---|
| `Chain` | One store of one context: its steps run in order, and it has a position of its own. |
| `ChainState` | What a store's position means against the steps the code knows for its chain. `UP_TO_DATE`, `BEHIND`, `AHEAD`, `DIRTY` |
| `ChainStatus` | Where one chain stands: its store's position, the state that position means against the steps the code knows, the steps it has not applied yet and the ones it has. |
| `ContextMigrations` | What one bounded context migrates: a name, the folder of its manifest and step bodies, and one engine per store it declares. |
| `InMemoryEngine` | An engine whose positions live in a dict: nothing is migrated, `applied` and `reverted` record what ran, and `fail_on` makes a step raise — so a test exercises the orchestrator's order, refusals and dirty marks without a store. |
| `MigrationEngine` | The contract a store implements to be migrated: it reads and records where the store stands, runs and reverts one step, and writes a new step's body. |
| `MigrationFailed` | A step failed; the steps before it stay applied, the ones after it did not run. |
| `MigrationRefused` | Nothing ran: the system is not where the command can start from, or it asked for something the code does not have. |
| `MigrationStatus` | Where the whole system stands: every chain by its key (`context/store`), and the one timeline every `upgrade` and `downgrade` walks. |
| `Migrations` | The orchestrator: every registered context's chains as one timeline, read, checked and moved forward or back as one. |
| `Position` | Where a store stands: the last step it applied — `None` before the first — and whether a step that could not run in a transaction failed part-way. |
| `Step` | One migration of one chain. |
| `TenantMigration` | What one tenant's run answered: the steps it applied, where its stores stand, or why it stopped — the other tenants went on. |
| `TenantMigrations` | The migrations of every tenant, run tenant by tenant — what `command_line(tenants=...)` drives; `Tenancy.migrations(migrations_of)` answers one. |
| `command_line` | Run one command — `status`, `upgrade`, `downgrade`, `revision`, `check`, `hash`, `resolve`, `adopt` — and answer the exit code. |

## `sincpro_framework.data_layer.object_storage`

| Name | What it is |
|---|---|
| `Access` | What a publication lets its holder do with an object. `READ`, `WRITE` |
| `FetchFailed` | A URL that did not answer in its time, could not be reached, or whose server failed (5xx) — nothing of it is stored; asking again later may succeed. |
| `FetchRefusal` | What a URL broke of the rules its fetch was given. `SCHEME_NOT_ALLOWED`, `HOST_NOT_ALLOWED`, `REDIRECTED`, `TOO_LARGE`, `ANSWERED` |
| `FetchRefused` | A URL given to fetch that breaks its rules, and why (`reason`) — refused before its bytes are read, or as soon as they break one; nothing of it is stored. |
| `FileRefusal` | Why a file is not taken. `EMPTY`, `TOO_LARGE`, `TYPE_NOT_ALLOWED` |
| `FileRefused` | A file not taken, and why (`reason`): empty, too large, or of a type not allowed — `found` is what its first bytes say it is, `None` when they say nothing; `allowed` and `max_bytes` what it was held to. |
| `FileType` | A format told by its signature — its value the MIME type it is stored with. `PDF`, `PNG`, `JPEG`, `GIF`, `WEBP`, `AVIF`, `HEIC`, `MP4`, `QUICKTIME`, `WEBM`, `MP3`, `WAV`, `OGG`, `ZIP`, `DOCX`, `XLSX`, `PPTX` |
| `Grant` | What a publication opens to once its first access is spent: another access, for its own time from that moment, its own number of uses. |
| `ImageProcessor` | Reads a picture and makes its renditions — refusing, with `ImageRefused`, what is not one. |
| `ImagePut` | A picture stored: the original as it came, and each rendition by name — each under its own key (`rendition_key`), its size in pixels in its metadata (`width`, `height`). |
| `ImageRefusal` | Why a file is not taken as a picture. `NOT_AN_IMAGE`, `FORMAT_NOT_ALLOWED`, `TOO_MANY_PIXELS`, `TOO_LARGE` |
| `ImageRefused` | A file sent as a picture that is not taken as one, and why (`reason`) — nothing of it is stored. |
| `ImageSize` | A rendition: its name, and the longest side it fits in — the other follows the picture's proportion. |
| `InMemoryObjectStore` | Objects in a dict, under a lock. |
| `Linked` | What a link opens: the object's key, and when the link ends. |
| `LocalObjectStore` | Objects under one directory, created when missing. |
| `ObjectAlreadyExists` | A put `if_absent` found an object under its key — another writer came first. |
| `ObjectNotFound` | No object is stored under the key asked. |
| `ObjectRef` | An object without its bytes: its key, what it is, and what was said of it. |
| `ObjectStorage` | Objects on one `ObjectStore`, and publications of them by id. |
| `ObjectStore` | Where objects are stored, by key. |
| `ObjectStream` | An object read by parts: a binary file of the standard library, with what the object is (`ref`) — what `csv`, `hashlib.file_digest`, `shutil.copyfileobj` and `put` take as they are. |
| `PillowImages` | Pictures read and encoded with Pillow, in-process. |
| `Processed` | A picture read: its size in pixels as it is shown (oriented), the type it was sent in — by what it is, not by its name —, and its renditions by name. |
| `Publication` | An object reachable by `id` until `expires_at`, `max_uses` times — every time with `None`. |
| `PublicationRefused` | A publication's id — or a signed link — that does not open its object, and why (`reason`). |
| `Refusal` | Why a publication's id does not open its object. `FORGED`, `UNKNOWN`, `EXPIRED`, `USED_UP`, `WRONG_ACCESS` |
| `Rendered` | One rendition, encoded: its bytes, their type, its size in pixels. |
| `S3CompatibleObjectStore` | Objects on one bucket of an object storage, under an optional prefix. |
| `StoredObject` | An object with its bytes: what `open` and `take` answer, in one read of the store. |
| `sniff` | The type the first bytes of a file say it is — `None` when they match no signature. |

## `sincpro_framework.data_layer.orm`

| Name | What it is |
|---|---|
| `AlembicEngine` | The chain of one context's `MetaData` on one `Database`. |
| `Consolidated` | The entities one flat class is made of: the core, then each extension. |
| `Database` | One engine, its pool and its session factory — and the rules every write through it follows, whoever opens the session. |
| `DatabaseAggregateRepository` | One aggregate, read and written through the database repository with everything it answers: analysis, bulk writes, the unit of work, and SQLAlchemy underneath. |
| `DatabaseIdempotencyRecords` | Records in `table`, completed in the unit of work in play on `database`. |
| `DatabaseKeyValue` | Keys, values and expiries in `table`. |
| `DatabaseNumbering` | Gapless numbers from `table`, in the unit of work in play on `database`. |
| `Isolation` | How much of what other transactions do a unit of work may see while it runs. `READ_COMMITTED`, `REPEATABLE_READ`, `SERIALIZABLE` |
| `JsonText` | A list or dict in Python, a JSON string in the column. |
| `Orphans` | What a child becomes when its root is removed, or no longer holds it. `REFUSE`, `DELETE`, `DETACH` |
| `PostgresNoticeChannel` | `LISTEN`/`NOTIFY` on `database`, on the channel `name`. |
| `Repository` | One database, read and written through one object. |
| `TableRelation` | The declaration from `sincpro_framework.ddd.entity.relations`, plus the kinds only a database has, declared once beside the table: |
| `TranslatedText` | A text in several languages — a `MultiLanguage`, or any mapping by language with a `default` — as a JSON object in the column, read back as a `MultiLanguage`. |
| `TypedJson` | A value of the declared type in Python, JSON in the column — `jsonb` on Postgres. |
| `Writes` | What the commit of a unit of work writes. `SAVED`, `CHANGED` |
| `invalidate_on_commit` | `cache`, told to `invalidate` each of `aggregates` — a subclass written counts — on every commit of `database` that wrote it; every aggregate written, when none is named. |
| `map_aggregates` | Maps each class to its table, once, switching on the version check for an `Entity`, and installs the relations on the classes: the declared ones, then the ones the foreign keys already say. |
| `map_events` | Maps `base` — the bounded context's event class — and every subclass of it to `table`. |
| `register_grain_translator` | Teaches the translator how another engine cuts a date. |
| `register_local_time_translator` | Teaches the translator how another engine reads an instant on a time zone's clock. |
| `register_part_translator` | Teaches the translator how another engine extracts a number from a date. |
| `template_table` | The tables a project declares, one file per kind — what the framework's conventions need. |
| `version_table` | The Alembic version table of one chain — one per (context × store), lower-cased and reduced to `[a-z0-9_]`. |

## `sincpro_framework.data_layer.orm.sqlalchemy.adapters.migrations`

| Name | What it is |
|---|---|
| `AlembicEngine` | The chain of one context's `MetaData` on one `Database`. |
| `version_table` | The Alembic version table of one chain — one per (context × store), lower-cased and reduced to `[a-z0-9_]`. |

## `sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table`

| Name | What it is |
|---|---|
| `SlotType` | How a key of the slot is read: the type of the field it becomes. `TEXT`, `INTEGER`, `NUMERIC`, `BOOLEAN` |
| `archive_columns` | The column an `ArchivableMixin` aggregate adds. |
| `audit_columns` | The two columns an `AuditedMixin` aggregate adds. |
| `entity_columns` | The four columns every `Entity` table starts with. |
| `entity_table` | A table for an `Entity` subclass: the four base columns, then the aggregate's own. |
| `event_columns` | The envelope every `DomainEvent` carries, for a table that stores one. |
| `event_table` | One row per domain event of the context, in the order they were committed. |
| `external_key_table` | One row per name an origin gives a record. |
| `idempotency_table` | The records `DatabaseIdempotencyRecords` stores: one row per idempotency key, its claim while the write runs, then its answer, completed in the write's own transaction. |
| `key_value_table` | A key, its bytes and when they expire — `NULL` never. |
| `numbering_table` | The counters `DatabaseNumbering` takes gapless numbers from: one row per series and scope, holding the last number taken. |
| `properties_column` | The column an extensible entity reserves from its first release. |
| `slot_field` | A key of the slot, mapped as a field of the entity. |

## `sincpro_framework.data_layer.orm.sqlalchemy.services.model_introspection`

| Name | What it is |
|---|---|
| `ModelIntrospection` | What this layer asks SQLAlchemy about a mapped class — the one place it does. |

## `sincpro_framework.data_layer.reads`

| Name | What it is |
|---|---|
| `aggregate_tag` | The name an aggregate is noted and invalidated by: its module and class. |
| `note_read` | Notes that `model` was read, in every unit of reading open now — the innermost and each one around it. |
| `noting_reads` | Opens a unit of reading and hands out the set the reads inside it fill. |
| `reading` | Whether some unit of reading is open — so a store skips the work when nobody listens. |

## `sincpro_framework.data_layer.repositories`

| Name | What it is |
|---|---|
| `MemoryNumbering` | Numbers held in the process: for a test, where there is no rollback to give them back. |
| `MemoryRepository` | Every read and write the vocabulary can answer without a database, a unit of work included. |

## `sincpro_framework.data_layer.store`

| Name | What it is |
|---|---|
| `ChangeNotice` | One topic, and where it stands now — empty when nothing is stored under it. |
| `ChangeNotices` | Where each topic stands, saved on `store` for `ttl` from its last write, and `channel`, what wakes whoever waits. |
| `DynamoKeyValue` | The `KeyValueStore` port on one DynamoDB table, expiry checked against `clock` on every read. |
| `Heard` | What a store calls with each message it hears of its channel. |
| `InMemoryKeyValue` | A dict of `key → (value, expires_at)` behind one lock — atomic within the process, and nothing beyond it: two replicas each have their own. |
| `InMemoryNoticeChannel` | This process's channel: every listener of the process hears every topic announced in it, in the announcer's thread. |
| `KeyValueStore` | The protocol a key-value engine satisfies: six abstract operations, `replace` when the store can compare before it writes, `get` for free, and `shared` — true unless the engine lives in this process only. |
| `Lease` | A lease taken: who holds it, its fence, and whether it was lost. |
| `LeaseLost` | The holder no longer holds the lease: its time passed before it was renewed, and somebody else may have taken it. |
| `LeaseState` | Where a name stands, as `Leases.state` reads it — three: expired is not free. `FREE`, `HELD`, `EXPIRED` |
| `LeaseTaken` | Somebody else holds the lease — the same work running elsewhere. |
| `Leases` | The leases of one store, under one prefix. |
| `Listeners` | The callbacks of one store, and — given `hearing` — the thread that feeds them. |
| `MemcachedKeyValue` | The `KeyValueStore` port on pymemcache, every write acknowledged (`noreply=False`). |
| `NoticeChannel` | How the processes waiting on topics are woken: a topic announced reaches every listener in every process that shares the channel — Redis pub/sub, Postgres `LISTEN`/`NOTIFY`, or this process's memory. |
| `RedisKeyValue` | The `KeyValueStore` port on redis-py — one command per operation, ttl in `PX`. |
| `RedisNoticeChannel` | Redis pub/sub: one `PUBLISH` on `{prefix}SINCPRO_NOTICE` per notice, one subscription per process however many listen. |
| `StoreBypass` | Open for `bypass_for` after any store failure; closed again by the clock alone. |
| `StoreUnavailable` | The store did not answer — down, unreachable, past its timeout. |
| `watch_notices` | The topics whose position moved from the one the client holds, as they move — on any number of stores, each with the positions the client last saw. |

## `sincpro_framework.ddd`

| Name | What it is |
|---|---|
| `ActiveRecordMixin` | The models of one bounded context, finding and saving their records through the repository its Features use. |
| `AggregateNotFound` | A read named one record by its identity and there is none: never stored, removed, or outside the scope the repository was narrowed to. |
| `AggregateRepository` | The baseline of one aggregate — every read and write `Repository` answers, with the aggregate already given. |
| `All` | Every part holds — `{"all": [...]}` on the wire, AND in SQL. |
| `Analyzes` | Folding the matches into numbers inside the store. |
| `Any` | At least one part holds — `{"any": [...]}` on the wire, OR in SQL. |
| `ArchivableMixin` | Put away rather than deleted: a mixin an aggregate opts into. |
| `Archive` | A record put away by its key — out of every list, still found by its key, never lost: a trash a `Restore` brings it back from and a `Purge` empties. |
| `Archived` | Which records of an archivable entity a reading brings: the live ones by default. `EXCLUDED`, `ONLY`, `INCLUDED` |
| `AuditedMixin` | Who wrote the record, beside when: a mixin an aggregate opts into. |
| `Bucket` | One group: what its rows share, how many there are, and how to see them. |
| `BusResolver` | A command on another bounded context's bus, carrying the reflected criteria. |
| `ByTenant` | Every tenant's value of one field, and the default a tenant with none of its own reads. |
| `ChangeTrackingMixin` | Opt-in, no fields of its own — a subclass declares nothing beyond what it already has. |
| `ChangeTrackingRepositoryMixin` | Three of `Repository`'s hooks, overridden: the baseline on the way out, the consolidated event — and an archiving or a restoring — on the way in, the deletion on the way out of the store. |
| `Changes` | What one collection has that another does not, by identity. |
| `Condition` | One question about one field. |
| `ConstraintViolation` | The database refused a write a rule of its own forbids: a reference to a row that does not exist, an empty value where one is required, a check. |
| `Count` | How many exist in total. |
| `CountMode` | How much a page pays to say how many there are in total: NONE asks no total (the cheapest page), CAPPED counts up to a ceiling and answers `Count(exact=False)` past it (the default), EXACT counts to the end, whatever it costs. `NONE`, `CAPPED`, `EXACT` |
| `Criteria` | One reading of an aggregate: which rows (`selection`), in what order, which page, what of each (`specification`), and how to group them when counted instead of listed. |
| `Currency` | A currency: its code, as the `str` it is, and the decimals its amounts carry. |
| `CurrencyMismatch` | Two amounts of different currencies added, subtracted, compared or converted by a rate of neither — BOB + USD is never a number; a rate converts them. |
| `Cursor` | Locating a page by where the previous one ended. **The strategy this engine implements.** |
| `Delete` | A record deleted by its key — `dry_run=True` says what would go, and deletes nothing. |
| `DeliverableEventMixin` | Marks the events heard beyond this bounded context — by a broker, by other services — and stores when one went out: the moment it happened is `created_at`, the moment it was delivered is another fact, the one an audit asks for. |
| `DomainError` | A rule of the business says no — the request was well formed, and the answer is a refusal. |
| `DomainEvent` | The envelope every event carries; a subclass adds what happened. |
| `DomainEvents` | A record's domain events, oldest first: what its context's event table holds about it. |
| `DraftState` | The record was answered from its owner's draft — what a form saved as a draft and nobody stored yet. |
| `Dropped` | A condition that was asked for and could not be honoured. |
| `DuplicateAggregate` | A save collided with a value the storage holds unique — an identity, a fingerprint. |
| `Edit` | A form's edit of one record: save it as the caller's draft, store it, or discard it. |
| `EditAction` | What an `Edit` does with the record the form holds — save it as a draft, store it, or drop it. `SAVE_DRAFT`, `SAVE`, `DISCARD` |
| `Entity` | The four fields every aggregate carries, as keyword-only defaults so a subclass can still declare its own fields positionally and without defaults — and one class method that says how a screen names the aggregate. |
| `EntityArchived` | What a `ChangeTrackingMixin` aggregate records when it is archived — put away, out of every reading, not lost. |
| `EntityCollection` | A page of records plus the metadata of where they came from. |
| `EntityDeleted` | What a `ChangeTrackingMixin` aggregate records when it is removed — kept in its context's history after the row is gone. |
| `EntityEdits` | The Feature that answers `Edit`, `Delete`, `Archive`, `Restore` and `Purge` for one entity — and every read `EntityReads` answers, so one Feature can serve a form whole. |
| `EntityID` | The framework's id of an entity's record — always a UUID v7, written as 32 lowercase hex: `EntityID[Issue]`, or `EntityID` alone. |
| `EntityImports` | The Feature that answers `Import` for one entity — and every read `EntityReads` answers, so one Feature can serve an entity's screens and its imports. |
| `EntityKey` | A context's own key of an entity's record: `EntityKey[User]` (a text), `EntityKey[Partner, int]`, `EntityKey[Device, UUID]`, or `EntityKey` alone — the key of the one entity an operation concerns. |
| `EntityReads` | The Feature that answers `Get`, `LiteralSearch` and `Search` for one entity. |
| `EntityRef` | One record, by its bounded context, its entity and its key. |
| `EntityRestored` | What a `ChangeTrackingMixin` aggregate records when it is brought back from the archive. |
| `EntityUpdated` | What any `ChangeTrackingMixin` aggregate emits by default — a dev overrides `change_event` only when a domain-specific name earns its place. |
| `EventSourcedMixin` | Makes an entity's state the sum of its events: `happened` records and applies one, `rebuilt` replays them, and a save appends the ones not stored yet. |
| `ExchangeRate` | What one `base` is worth in `quote`, on a date, by a source — stored beside what it converted, so a conversion is never computed again with another day's rate. |
| `ExchangeRates` | The rates of a date. |
| `Export` | Every record by criteria, as a file — Parquet, an Arrow stream, JSON Lines, or the CSV or Excel sheet an import reads back —, read a page at a time from one snapshot and streamed as it is written. |
| `ExportFormat` | What an export is written as. `PARQUET`, `ARROW`, `JSON_LINES`, `CSV`, `EXCEL` |
| `ExternalKey` | One record's name in one origin: unique by `(scope, origin, entity_type, key)`. |
| `FieldMeta` | The definition of one field as a client needs it: its type, what it may be asked, how a form shows it and, for a relation or a value object, what is on the other side. |
| `FieldState` | How a form shows one field for the record a preview built: its hints, evaluated. |
| `FieldType` | The logical type of a field — what a client renders and which operators it offers — as opposed to the Python type it was declared with. `TEXT`, `INTEGER`, `NUMBER`, `BOOLEAN`, `DATE`, `DATETIME`, `TEXT_LIST`, `TRANSLATED`, `EMBEDDED`, `MANY2ONE`, `ONE2MANY`, `MANY2MANY`, `UUID`, `UNKNOWN` |
| `FormWarning` | A warning to a form about the values it holds; it refuses nothing. |
| `FromContext` | A value of the server's own context — the user, the tenant, a date it holds — never one the client sends. |
| `FromField` | Another field of the same row: a column compared with a column. |
| `Get` | One record by its key (`DEFAULT_GET_ID`), as the entity's `DEFAULT_READING` brings it. |
| `GetMany` | Several records by their keys, as a list in the order asked, each as the entity's `DEFAULT_READING` brings it. |
| `Grain` | A calendar unit a date snaps to the start of. `DAY`, `WEEK`, `MONTH`, `QUARTER`, `YEAR` |
| `Hook` | One concern around an aggregate: its moments are the methods it implements. |
| `Hooks` | The hooks of a bounded context: registered with `on`, ordered, and handed to a repository whole. |
| `INumbering` | Gapless numbers per series and scope. |
| `IRepository` | What every store answers, whatever is underneath: the baseline of reading and writing, and the hooks around both. |
| `Import` | The records of one entity, from a file the command carries — on the bus: a console, a demo loader, a test. |
| `ImportFormat` | What the content of an import is written in. `CSV`, `JSON`, `JSON_LINES`, `EXCEL` |
| `ImportMode` | What an import does with a record the file names: create it, update it, or either. `CREATE_OR_UPDATE`, `CREATE`, `UPDATE` |
| `ImportRefused` | A file an import does not take: every record it could not read, find or judge, each pointing at its cell, so the file is fixed in one round. |
| `ImportUpload` | The records of one entity, from a file uploaded beforehand and named by its id — the command REST and MCP publish, as every file travels: uploaded once by its own `PUT`, never inside a command. |
| `InMemoryExchangeRates` | Rates held by this process — for tests, a script, a service with few rates. |
| `Increment` | What `update_all` adds to the value each row holds, in the statement that writes it: a counter many writers move at once, with no read between them to race. |
| `InvalidCriteria` | What was asked cannot be answered: an ordering that would lose rows, a cursor from another ordering, a field that is not there. |
| `LiteralSearch` | What a select asks: the literal the user typed, matched the way the entity's `search` says. |
| `Meta` | What a caller is told about an aggregate: one map of fields, scalar, embedded and relational alike, each saying with `type` which it is. |
| `Money` | An amount in its currency. |
| `MultiCurrency` | An amount in the currency it happened in, and its equivalents. |
| `MultiLanguage` | A text in several languages. |
| `Not` | The part does not hold — `{"negate": {...}}` on the wire. |
| `Now` | The current instant, in UTC. |
| `Offset` | Locating a page by counting rows from the start. **What everybody else does.** |
| `Operator` | How a question is asked. **The enum's value is how it is written outside**, so the definition publishes these same symbols in `ops` and no translation table exists anywhere. `EQ`, `NE`, `IN`, `NOT_IN`, `LIKE`, `STARTS_WITH`, `GT`, `GTE`, `LT`, `LTE`, `IS_NULL`, `CONTAINS`, `NOT_CONTAINS`, `BETWEEN` |
| `PageFormat` | How a search's page travels. `AUTO`, `JSON`, `PARQUET` |
| `Pagination` | How many, and from where. |
| `Part` | A number extracted from a date: the month of the year, whatever the year. `YEAR`, `QUARTER`, `MONTH`, `ISO_WEEK`, `DAY_OF_WEEK`, `DAY_OF_MONTH`, `HOUR` |
| `Period` | A span of the calendar as a range `[start, end)`: only with the operator `between`. |
| `Periods` | A calendar span, as a closed range `[start, end)`. `TODAY`, `YESTERDAY`, `TOMORROW`, `THIS_WEEK`, `LAST_WEEK`, `NEXT_WEEK`, `THIS_MONTH`, `LAST_MONTH`, `NEXT_MONTH`, `THIS_QUARTER`, `LAST_QUARTER`, `NEXT_QUARTER`, `THIS_YEAR`, `LAST_YEAR`, `NEXT_YEAR` |
| `Pivot` | A table of groups crossed by groups: rows down one axis, columns across the other, a folded cell where they meet. |
| `PivotCell` | One cell of a pivot: what its rows share on both axes, how many there are, and the numbers folded out of them. |
| `Presentation` | How a form shows each field: hints a client may override, none of them checked. |
| `PreviewEntity` | A form's question: these values, this field changed — what does the record become? |
| `Purge` | The records archived longer ago than `older_than`, deleted for good — what a cron of the project runs when it wants its trash emptied; the framework never schedules it. |
| `Query` | What any command that reads carries: what is asked (`criteria`), and where the reading goes on from (`cursor`). |
| `ReadsAggregates` | The baseline of reading: every store answers these, with the same meaning. |
| `Reference` | An entity of another bounded context, named once where every context may read it (`shared/`), so a key says whose it is without importing that context. |
| `Relation` | One relation, declared once beside the aggregate's mapping. |
| `RelationAttribute` | What a persistence adapter puts on an entity's class for each relation it manages, and what the domain asks it — every answer given without reading anything. |
| `RelationKind` | How a relation is brought — the one word every reader branches on. `RESOLVER`, `FOREIGN_KEY`, `MANY_TO_MANY`, `ID_LIST` |
| `RelationNotResolved` | A relation was read that nobody asked for, outside a unit of work. |
| `Rendition` | A smaller copy of a stored picture: `thumb` for a list's line, `view` for a record. |
| `Resolver` | Answers the related records for these keys, honouring what of the criteria it can. |
| `ResponseEdit` | What an edit answers: the record as it is now — its computed fields up to date — each field's state over it and what the domain warned the form about. |
| `ResponseImport` | What an import did: how many records it created, updated and left as they were, the records it left out under `skip_invalid=True`, each pointing at its cell, and the columns it left out because they name no field. |
| `ResponsePaginatedQuery` | What any paged answer returns beside its records. |
| `ResponsePreviewEntity` | What a preview answers: the values the form does not have yet, each field's state over the new record, and what the domain warned. |
| `ResponseRecord` | What a read of one record returns beside it. |
| `ResponseRecords` | What a read of several records by their identities returns: a list, not a page. |
| `Restore` | An archived record brought back by its key, into every reading again. |
| `Search` | A page by criteria: each record as the entity's `DEFAULT_READING` brings it, in its `DEFAULT_ORDER`, unless the criteria names its own. |
| `Sort` | One key of an ordering: a field, ascending unless `descending` — Sort(field="registered_at", descending=True) is written "-registered_at". |
| `Specification` | Field name → the criteria that says how to bring it. |
| `StaleAggregate` | A save found a newer version of the aggregate than the one it was handed. |
| `StoreCapabilities` | What one store can honour **on the engine underneath it** — the part a type cannot say, because the same class runs on several engines. |
| `StoredFile` | A file a record holds. |
| `Streamed` | An answer too large to hold: its bytes as they are produced, what they are, and the name to save them under — what an export answers. |
| `TEXT` | Where a template leaves the text a person typed: an entity's `DEFAULT_LITERAL_SEARCH`. |
| `Through` | Some record the relation holds answers the selection — `{"through": "lines", "selection": {...}}` on the wire, a correlated EXISTS in SQL. |
| `TimedOut` | The engine stopped at a bound the unit of work set: a row lock it was told not to wait for (`nowait`), or a statement past `timeout`. |
| `Today` | The current date, in the context's timezone. |
| `TransactionConflict` | The transaction lost to another one running at the same time: a serialization failure, a deadlock, a row lock it would not wait for. |
| `Transacts` | Several reads and writes as one transaction, and what waits for its end. |
| `Upserted` | What an upsert wrote, per distinct key: inserted or overwritten, and left as it was — a conflict with nothing to overwrite, or a stored row outside the repository's scope. |
| `ValueObject` | A value object type over a primitive: a subclass of `base` whose every construction goes through `validate_fn` and holds `holds`. |
| `Violation` | A stored record that breaks a rule: which one, what the rule says, and where it points. |
| `When` | The fields a hint covers while a condition holds — a condition of the language, written as Python over the entity or built. |
| `Widget` | The widgets a field is shown with by default, chosen from its type. `TEXT`, `TEXTAREA`, `HTML`, `NUMBER`, `DECIMAL`, `MONEY`, `DATE`, `DATETIME`, `CHECKBOX`, `SELECT`, `TAGS`, `TRANSLATED`, `BY_TENANT`, `MANY2ONE`, `LINES`, `MANY2MANY`, `EMBEDDED`, `IDENTIFIER`, `FILE`, `IMAGE` |
| `WritesAggregates` | The baseline of writing: an aggregate goes in whole and comes out whole, through its hooks, version checked. |
| `WritesInBulk` | The writes that skip the aggregate on purpose, and are named for it: no hook, no cascade. |
| `apply_values` | Put a form's values on `record`, each read as its field's type, and answer which fields now hold another value. |
| `check` | The method checks a rule over `watches`: `@check(lambda p: [p.deadline, p.state])`. |
| `compute` | The method computes `field` from `depends`: `@compute(lambda i: i.total, depends=lambda i: [i.subtotal, i.discount])`. |
| `computed` | A dataclass field the entity computes rather than stores. |
| `detail_of` | What one record brings: the entity's `DEFAULT_READING` as the criteria a read starts from, for `get(identity, detail=...)`. |
| `expression_of` | The expression `predicate` says about a record of `entity`, read from its syntax tree — typed by `entity`, so a type checker reads each field and value against it. |
| `history_of` | The criteria that reads the histories of several records together, each by its type and identity — what one `DomainEvents` cannot ask, as an issue with its runs. |
| `linking` | The block in which every record answer writes each stored file and rendition with `link(key)` — what a gateway that serves files puts around each request. |
| `matching` | The select for a literal: the entity's `DEFAULT_LITERAL_SEARCH` filled with it, a short page of references (`literal_criteria`). |
| `read_only` | A block where every write is refused and the warnings for the form are collected. |
| `recompute` | Run, in order, every computation the change reaches — the records inside it first — and answer the fields of `record` it changed; inside `read_only()`, warn the form of every check the change reaches. |
| `utc_now` | Aware, in UTC. |
| `violations_of` | Every record of `entity` the criteria reads — every one, when none is given — that breaks `check`, an `@check` method of the entity. |
| `warn_form` | Warn the form about its values, refusing nothing. |

## `sincpro_framework.ddd.criteria`

| Name | What it is |
|---|---|
| `Aggregation` | The pieces both engines — SQL and memory — share to answer a grouping the same way. |
| `All` | Every part holds — `{"all": [...]}` on the wire, AND in SQL. |
| `Any` | At least one part holds — `{"any": [...]}` on the wire, OR in SQL. |
| `Any_` | At least one part holds — `{"any": [...]}` on the wire, OR in SQL. |
| `Archived` | Which records of an archivable entity a reading brings: the live ones by default. `EXCLUDED`, `ONLY`, `INCLUDED` |
| `Bucket` | One group: what its rows share, how many there are, and how to see them. |
| `Condition` | One question about one field. |
| `CountMode` | How much a page pays to say how many there are in total: NONE asks no total (the cheapest page), CAPPED counts up to a ceiling and answers `Count(exact=False)` past it (the default), EXACT counts to the end, whatever it costs. `NONE`, `CAPPED`, `EXACT` |
| `Criteria` | One reading of an aggregate: which rows (`selection`), in what order, which page, what of each (`specification`), and how to group them when counted instead of listed. |
| `Cursor` | Locating a page by where the previous one ended. **The strategy this engine implements.** |
| `CursorKeys` | The keys of a page's last row and the ordering they belong to. |
| `Evaluation` | Whether a filter holds, asked in memory by the same rules the ORM translates to SQL. |
| `Expression` | A filter: one condition, or a group of them. |
| `Formulas` | The formulas of the language: read from a method's body, answered over a record. |
| `FromContext` | A value of the server's own context — the user, the tenant, a date it holds — never one the client sends. |
| `FromField` | Another field of the same row: a column compared with a column. |
| `Grain` | A calendar unit a date snaps to the start of. `DAY`, `WEEK`, `MONTH`, `QUARTER`, `YEAR` |
| `Grouping` | How a result set is split: the levels, and the numbers folded out of every group. |
| `GroupingLevel` | One level of grouping: the field it splits by, and how. |
| `MULTI_VALUED` | The operators whose value is a list. |
| `Measure` | One number a group answers: a function over a field, under a name the caller chose. |
| `MeasureFunction` | The functions a measure may ask for — and a list adds a column up with (`Presentation.totals`). `SUM`, `AVG`, `MIN`, `MAX`, `COUNT`, `COUNT_DISTINCT`, `PERCENTILE`, `MEDIAN`, `BOOL_AND`, `BOOL_OR` |
| `Node` | What every part of a filter tree is — a `Condition`, an `All`, an `Any_` or a `Not` — and what is read of a tree without answering it. |
| `Not` | The part does not hold — `{"negate": {...}}` on the wire. |
| `Now` | The current instant, in UTC. |
| `Offset` | Locating a page by counting rows from the start. **What everybody else does.** |
| `Operator` | How a question is asked. **The enum's value is how it is written outside**, so the definition publishes these same symbols in `ops` and no translation table exists anywhere. `EQ`, `NE`, `IN`, `NOT_IN`, `LIKE`, `STARTS_WITH`, `GT`, `GTE`, `LT`, `LTE`, `IS_NULL`, `CONTAINS`, `NOT_CONTAINS`, `BETWEEN` |
| `Pagination` | How many, and from where. |
| `Param` | A value the caller supplied for this call: a typed text, a step's result. |
| `Part` | A number extracted from a date: the month of the year, whatever the year. `YEAR`, `QUARTER`, `MONTH`, `ISO_WEEK`, `DAY_OF_WEEK`, `DAY_OF_MONTH`, `HOUR` |
| `Period` | A span of the calendar as a range `[start, end)`: only with the operator `between`. |
| `Periods` | A calendar span, as a closed range `[start, end)`. `TODAY`, `YESTERDAY`, `TOMORROW`, `THIS_WEEK`, `LAST_WEEK`, `NEXT_WEEK`, `THIS_MONTH`, `LAST_MONTH`, `NEXT_MONTH`, `THIS_QUARTER`, `LAST_QUARTER`, `NEXT_QUARTER`, `THIS_YEAR`, `LAST_YEAR`, `NEXT_YEAR` |
| `Pivot` | A table of groups crossed by groups: rows down one axis, columns across the other, a folded cell where they meet. |
| `PivotCell` | One cell of a pivot: what its rows share on both axes, how many there are, and the numbers folded out of them. |
| `Predicates` | What reads a lambda's syntax tree, for the framework's own readers of a declaration — a form hint's `When(i.state != …, …)` among them. |
| `RESOLVERS` | Every dynamic value the engine reads, as `Meta.resolvers` publishes it. |
| `Resolution` | Reading a filter's dynamic values, on the server, with its own clock and context. |
| `ResolutionContext` | What a dynamic value needs to become a literal. |
| `ResolverMeta` | What the server offers as a dynamic value, so a filter builder lists them without being told twice: a keyword a project registers appears in every client with no client release. |
| `Sort` | One key of an ordering: a field, ascending unless `descending` — Sort(field="registered_at", descending=True) is written "-registered_at". |
| `Span` | A signed amount of time, by unit. |
| `Specification` | Field name → the criteria that says how to bring it. |
| `TEXT` | Where a template leaves the text a person typed: an entity's `DEFAULT_LITERAL_SEARCH`. |
| `TOLERANT` | The validation context that reads a query leaving out the keys it does not know. |
| `Through` | Some record the relation holds answers the selection — `{"through": "lines", "selection": {...}}` on the wire, a correlated EXISTS in SQL. |
| `Today` | The current date, in the context's timezone. |
| `expression_of` | The expression `predicate` says about a record of `entity`, read from its syntax tree — typed by `entity`, so a type checker reads each field and value against it. |

## `sincpro_framework.ddd.editing`

| Name | What it is |
|---|---|
| `FormWarning` | A warning to a form about the values it holds; it refuses nothing. |
| `apply_values` | Put a form's values on `record`, each read as its field's type, and answer which fields now hold another value. |
| `read_only` | A block where every write is refused and the warnings for the form are collected. |
| `recompute` | Run, in order, every computation the change reaches — the records inside it first — and answer the fields of `record` it changed; inside `read_only()`, warn the form of every check the change reaches. |
| `warn_form` | Warn the form about its values, refusing nothing. |

## `sincpro_framework.ddd.editing.drafts`

| Name | What it is |
|---|---|
| `refuse_stale` | Refuse to activate a draft over a record that changed since the draft started. |

## `sincpro_framework.ddd.entity`

| Name | What it is |
|---|---|
| `ArchivableMixin` | Put away rather than deleted: a mixin an aggregate opts into. |
| `AuditedMixin` | Who wrote the record, beside when: a mixin an aggregate opts into. |
| `Entity` | The four fields every aggregate carries, as keyword-only defaults so a subclass can still declare its own fields positionally and without defaults — and one class method that says how a screen names the aggregate. |
| `EntityID` | The framework's id of an entity's record — always a UUID v7, written as 32 lowercase hex: `EntityID[Issue]`, or `EntityID` alone. |
| `EntityKey` | A context's own key of an entity's record: `EntityKey[User]` (a text), `EntityKey[Partner, int]`, `EntityKey[Device, UUID]`, or `EntityKey` alone — the key of the one entity an operation concerns. |
| `EntityRef` | One record, by its bounded context, its entity and its key. |
| `EventSourcedMixin` | Makes an entity's state the sum of its events: `happened` records and applies one, `rebuilt` replays them, and a save appends the ones not stored yet. |
| `RECORDED` | Where an entity holds the events it recorded, until its repository stores them. |
| `Reference` | An entity of another bounded context, named once where every context may read it (`shared/`), so a key says whose it is without importing that context. |
| `utc_now` | Aware, in UTC. |

## `sincpro_framework.ddd.events`

| Name | What it is |
|---|---|
| `ChangeTrackingMixin` | Opt-in, no fields of its own — a subclass declares nothing beyond what it already has. |
| `DeliverableEventMixin` | Marks the events heard beyond this bounded context — by a broker, by other services — and stores when one went out: the moment it happened is `created_at`, the moment it was delivered is another fact, the one an audit asks for. |
| `DomainEvent` | The envelope every event carries; a subclass adds what happened. |
| `EntityArchived` | What a `ChangeTrackingMixin` aggregate records when it is archived — put away, out of every reading, not lost. |
| `EntityDeleted` | What a `ChangeTrackingMixin` aggregate records when it is removed — kept in its context's history after the row is gone. |
| `EntityRestored` | What a `ChangeTrackingMixin` aggregate records when it is brought back from the archive. |
| `EntityUpdated` | What any `ChangeTrackingMixin` aggregate emits by default — a dev overrides `change_event` only when a domain-specific name earns its place. |
| `NAME` | The attribute of an event that is its identity on every wire. |

## `sincpro_framework.ddd.events.mixins`

| Name | What it is |
|---|---|
| `ChangeTrackingMixin` | Opt-in, no fields of its own — a subclass declares nothing beyond what it already has. |
| `DeliverableEventMixin` | Marks the events heard beyond this bounded context — by a broker, by other services — and stores when one went out: the moment it happened is `created_at`, the moment it was delivered is another fact, the one an audit asks for. |
| `EntityArchived` | What a `ChangeTrackingMixin` aggregate records when it is archived — put away, out of every reading, not lost. |
| `EntityDeleted` | What a `ChangeTrackingMixin` aggregate records when it is removed — kept in its context's history after the row is gone. |
| `EntityRestored` | What a `ChangeTrackingMixin` aggregate records when it is brought back from the archive. |
| `EntityUpdated` | What any `ChangeTrackingMixin` aggregate emits by default — a dev overrides `change_event` only when a domain-specific name earns its place. |

## `sincpro_framework.ddd.exceptions`

| Name | What it is |
|---|---|
| `DomainError` | A rule of the business says no — the request was well formed, and the answer is a refusal. |

## `sincpro_framework.ddd.importing`

| Name | What it is |
|---|---|
| `EntityImports` | The Feature that answers `Import` for one entity — and every read `EntityReads` answers, so one Feature can serve an entity's screens and its imports. |
| `ExternalKey` | One record's name in one origin: unique by `(scope, origin, entity_type, key)`. |
| `Import` | The records of one entity, from a file the command carries — on the bus: a console, a demo loader, a test. |
| `ImportFormat` | What the content of an import is written in. `CSV`, `JSON`, `JSON_LINES`, `EXCEL` |
| `ImportMode` | What an import does with a record the file names: create it, update it, or either. `CREATE_OR_UPDATE`, `CREATE`, `UPDATE` |
| `ImportOutcome` | What the import did with one record. `CREATED`, `UPDATED`, `UNCHANGED` |
| `ImportRecord` | One record of the file on its way to the store: where it is, its values, how the file names it, and what became of it. |
| `ImportRow` | One row of the file: where it is, and its cells as nested values. |
| `ImportUpload` | The records of one entity, from a file uploaded beforehand and named by its id — the command REST and MCP publish, as every file travels: uploaded once by its own `PUT`, never inside a command. |
| `ResponseImport` | What an import did: how many records it created, updated and left as they were, the records it left out under `skip_invalid=True`, each pointing at its cell, and the columns it left out because they name no field. |

## `sincpro_framework.ddd.metamodel`

| Name | What it is |
|---|---|
| `Declaration` | Everything an entity declares, with field names in place of lambdas. |
| `Model` | The compiled entity every reader takes its part from. |
| `StoreFacts` | What a store adds to a model's description. |
| `StoredField` | A field as the store keeps it: what it holds, and whether a row may leave it empty. |
| `contract_of` | The published contract of `declared`: its JSON Schema 2020-12 with one `x-sincpro` per schema and per property, and the entities its fields hold under `$defs`. |
| `description_of` | The description of `declared` as a store with these `facts` holds it — with none, as the annotations say it and with no identity: a value object, or a check a store did not ask for. |
| `forget_models` | The models of `declared` — every model, when none is named — compiled again when next read: what a mapping or an extension calls once it changed what a class declares. |
| `model_of` | The compiled model of `declared` — compiled the first time, the same object after. |
| `register_facts_source` | Teaches the published contract to ask another store what it knows of the classes it keeps: the field a record is found by, what may be empty, which relation a filter crosses. |

## `sincpro_framework.ddd.money`

| Name | What it is |
|---|---|
| `ISO_CURRENCIES` | Every ISO 4217 currency, by its code — what a code is read as unless a subclass says more. |

## `sincpro_framework.ddd.reads`

| Name | What it is |
|---|---|
| `DomainEvents` | A record's domain events, oldest first: what its context's event table holds about it. |
| `EntityReads` | The Feature that answers `Get`, `LiteralSearch` and `Search` for one entity. |
| `FieldState` | How a form shows one field for the record a preview built: its hints, evaluated. |
| `Get` | One record by its key (`DEFAULT_GET_ID`), as the entity's `DEFAULT_READING` brings it. |
| `GetMany` | Several records by their keys, as a list in the order asked, each as the entity's `DEFAULT_READING` brings it. |
| `LiteralSearch` | What a select asks: the literal the user typed, matched the way the entity's `search` says. |
| `PreviewEntity` | A form's question: these values, this field changed — what does the record become? |
| `ResponsePreviewEntity` | What a preview answers: the values the form does not have yet, each field's state over the new record, and what the domain warned. |
| `Search` | A page by criteria: each record as the entity's `DEFAULT_READING` brings it, in its `DEFAULT_ORDER`, unless the criteria names its own. |
| `Violation` | A stored record that breaks a rule: which one, what the rule says, and where it points. |
| `history_of` | The criteria that reads the histories of several records together, each by its type and identity — what one `DomainEvents` cannot ask, as an issue with its runs. |
| `violations_of` | Every record of `entity` the criteria reads — every one, when none is given — that breaks `check`, an `@check` method of the entity. |

## `sincpro_framework.ddd.references`

| Name | What it is |
|---|---|
| `EntityRefResolution` | The Feature that answers `Resolve` with the dependency named `refs`: an `EntityRefs` over the bounded contexts it may read. |
| `EntityRefs` | Resolves refs over the bounded contexts it is given. |
| `Resolve` | Records of any bounded context by their refs, each read by its own `Get`. |
| `ResolvedRecord` | One ref a `Resolve` asked, with the record it names. |
| `ResponseResolve` | The records a `Resolve` asked for, in the order asked. |

## `sincpro_framework.ddd.repositories`

| Name | What it is |
|---|---|
| `ActiveRecordMixin` | The models of one bounded context, finding and saving their records through the repository its Features use. |
| `AggregateRepository` | The baseline of one aggregate — every read and write `Repository` answers, with the aggregate already given. |
| `Analyzes` | Folding the matches into numbers inside the store. |
| `ChangeTrackingRepositoryMixin` | Three of `Repository`'s hooks, overridden: the baseline on the way out, the consolidated event — and an archiving or a restoring — on the way in, the deletion on the way out of the store. |
| `Extends` | A store that holds what an extension adds apart from the entity, and can give a stored record the rows of one it does not have yet. |
| `Hook` | One concern around an aggregate: its moments are the methods it implements. |
| `Hooks` | The hooks of a bounded context: registered with `on`, ordered, and handed to a repository whole. |
| `INumbering` | Gapless numbers per series and scope. |
| `IRepository` | What every store answers, whatever is underneath: the baseline of reading and writing, and the hooks around both. |
| `Increment` | What `update_all` adds to the value each row holds, in the statement that writes it: a counter many writers move at once, with no read between them to race. |
| `PublishOnCommit` | Hands the events a write recorded to a publisher once it committed. |
| `ReadsAggregates` | The baseline of reading: every store answers these, with the same meaning. |
| `StoreCapabilities` | What one store can honour **on the engine underneath it** — the part a type cannot say, because the same class runs on several engines. |
| `Transacts` | Several reads and writes as one transaction, and what waits for its end. |
| `Upserted` | What an upsert wrote, per distinct key: inserted or overwritten, and left as it was — a conflict with nothing to overwrite, or a stored row outside the repository's scope. |
| `WritesAggregates` | The baseline of writing: an aggregate goes in whole and comes out whole, through its hooks, version checked. |
| `WritesInBulk` | The writes that skip the aggregate on purpose, and are named for it: no hook, no cascade. |

## `sincpro_framework.ddd.repositories.mixins`

| Name | What it is |
|---|---|
| `ChangeTrackingRepositoryMixin` | Three of `Repository`'s hooks, overridden: the baseline on the way out, the consolidated event — and an archiving or a restoring — on the way in, the deletion on the way out of the store. |

## `sincpro_framework.entrypoints`

| Name | What it is |
|---|---|
| `Binding` | What one use case declares for one wire. |
| `Buses` | `{"billing": billing}` names each bus; `[billing, sales]` publishes each under its own name. |
| `Catalog` | One UseFramework instance as a filtered list of Features/ApplicationServices. |
| `CheckReport` | One readiness check, as it answered. |
| `Deprecation` | A binding on its way out: since when, when it stops being answered, and the DTO that replaces it. |
| `Entrypoint` | MCP facade over one UseFramework instance: every JSON-safe use case a tool named by its DTO class, with no declaration needed. |
| `Exposure` | `DECLARED` publishes only the use cases with a binding for the gateway's wire — nothing is public by forgetting; `CATALOG` publishes every use case of every bus, and logs each one it publishes, so an automatic surface is never a surprise. `DECLARED`, `CATALOG` |
| `FastApiGateway` | The REST wire on FastAPI — the buses' surface as `APIRouter`s, or as a whole app. |
| `Gateway` | What every entrypoint shares: the buses it serves, each as a filtered `Catalog`, and the resolution of which use cases its wire publishes. |
| `Group` | The conventions of one bounded context on a wire — `None` leaves the wire's default: REST a prefix, tags and a version segment; JSON-RPC a namespace; gRPC a package. |
| `GrpcBinding` | A method of a gRPC service — `service` splits a context's one service. |
| `GrpcGateway` | gRPC facade over one or more UseFramework instances. |
| `Loop` | A loop this process can run: `run` blocks, `stop` makes it return. |
| `ManifestEntry` | One operation of a surface, as an inventory reads it — JSON-safe, so a project snapshots `gateway.manifest()` in a test and every change to its public surface shows in the diff. |
| `McpBinding` | An MCP tool. |
| `McpGateway` | MCP over one or more bounded contexts — the declared surface, each use case a tool. |
| `NotReady` | A readiness check did not pass — answered 503 by every HTTP wire, the failing checks named. |
| `Operation` | One published use case, as facts a wire derives from: which context, which Command and handler, its kind and schemas, who may call it, and the bound `run` and `call` every wire goes through — the bus, never `execute`, so no guard or stage is skipped. |
| `PackedFeatureOrAppService` | One Feature or ApplicationService, packed for a JSON-speaking driving adapter. |
| `Poll` | Call `tick` every `every`, on the thread that called `run`, until `stop`. |
| `Process` | Run each loop on its own thread until `stop`, or until SIGINT or SIGTERM. |
| `Profile` | How `FastApiGateway` derives its routes: `RESOURCE`, the default, publishes only what a use case declares (`@rest...`, `Exposure.DECLARED`); `RPC` publishes every use case (`Exposure.CATALOG`) at `POST /{group}/{kebab(Dto)}` — RPC over HTTP, never REST. `RESOURCE`, `RPC` |
| `QueueBinding` | A use case run from a broker: a Command it `consumes` from one channel, point to point, from the `producers` allowed; or a DomainEvent it `hears` in a consumer `group`. |
| `QueueGateway` | The queue entrypoint: the buses' declared Commands consumed and their events heard from one broker, every delivery settled from its verdict. |
| `ReadinessChecks` | The readiness checks of a service, by name. |
| `ReadinessReport` | Every readiness check of a gateway, as they answered: ready when each one is. |
| `Resolved` | One operation with its binding resolved by precedence — what a wire builds from. |
| `RestBinding` | An HTTP operation: `method` + `path`, a template whose `{field}` names a Command field; `location` a template whose `{field}` names a response field (the `Location` of a 201). |
| `RestGateway` | The REST wire on Starlette — every published use case a route, the whole described by one OpenAPI 3.1 document. |
| `RpcBinding` | A JSON-RPC method; `name` without the `rpc.` prefix the specification reserves. |
| `RpcGateway` | JSON-RPC 2.0 over the declared surface of one or more buses. |
| `Wire` | A transport the framework publishes on — a project implements one for its CLI, its webhook receiver, its queue consumer. |
| `architecture_markdown` | A view (`architecture_view`) as a Markdown page: tables a person scans, the integrations drawn as a Mermaid graph — the same facts, in the same order, as the JSON an agent reads. |
| `architecture_of` | The architecture map of `targets` — one bus, every bus a process serves (`registry.all()`), or the gateways that serve them, which add how each use case is reached from outside. |
| `architecture_review` | A prompt for an agent to review the architecture of `targets`, followed by what it reviews: the view by priority (`architecture_view`) as Markdown — the composition, then each context, or `context` alone —; with `full`, the whole map as compact JSON instead (`focused` on `context` when given), for a review that needs every shape and route. |
| `architecture_view` | The map (`architecture_of`) read by priority: the whole composition, or `context` alone — domain, use cases, events, integrations, access, surface, health, in that order. |
| `architecture_views` | The views of a map: the whole `composition`, and each of its `contexts` by name — or, with `context`, that one alone (an unknown one raises `ProgrammingError`). |
| `bus_call` | A hand-written servicer's call to the bus, on the path a generated method takes — the `[grpc]` extra. |
| `client_contracts` | The client contract of each bounded context `gateways` publish — one gateway per wire, or a single one —, by the alias they publish it under. |
| `composition_of` | The buses and gateways `targets` names — a bus, a gateway, a registry (`.all()`), or any collection mixing them —, every bus a gateway was given included, each once, in order. |
| `declare` | Record `binding` for the handler `cls` — what every exposure decorator does, and what a project's own transport's decorator does with its own binding type. |
| `effective_patterns` | How many mechanisms answer one question, weighed by use: `exp(H)`, the Shannon entropy `H = −Σ pᵢ·ln pᵢ` of their shares (Hill number of order 1), to two decimals. |
| `export_architecture` | Write the architecture map of `targets` to `path` as JSON — keys sorted, indented, ending in a newline, so the same code writes the same bytes and a diff shows only what changed — and answer its version. |
| `export_architecture_view` | Write the architecture view of `targets` into `directory`: `index.md` and `index.json` for the whole composition, `<context>.md` and `<context>.json` for each context — or for `context` alone — and answer the map's version. |
| `export_client_contract` | Write each bounded context's contract to `<out_dir>/<alias>.contract.json` — for a build or a CI step, nothing served — and answer where each one went, by alias. |
| `focused` | The map seen from one context: that context alone in `contexts`, the problems that name it, every integration — whole where it takes part, the bare edge elsewhere, so cycles and layers still read — and `summary`, `patterns` and `complexity` the composition's, so the context is read against the whole. |
| `grpc` | A gRPC method — the context's `{Alias}Service` and the DTO's name without its kind, unless given. |
| `internal` | Mark this Feature, ApplicationService or Command as on no entrypoint. |
| `mcp` | An MCP tool — its name derived from the DTO, `read_only` from the Command's kind. |
| `queue` | The queue decorator — `@queue.consumes(channel)` for a Command, `@queue.hears()` for an event. |
| `rest` | The REST decorator — `@rest.post("/invoices")`, `@rest()` to derive it all, or `@rest.resource("/orders")` for a component. |
| `rpc` | A JSON-RPC method — `name` derived (`billing.issue_invoice`) when not given. |
| `sqs_handler` | The function Lambda calls: every record run through the queue wire of a `QueueGateway` over `buses`, the ones it did not ack answered as failures. |
| `subscribe` | Subscribe the broker to the channel of every event the buses registered; answer the channels. |

## `sincpro_framework.entrypoints.__main__`

| Name | What it is |
|---|---|
| `main` | Run the command `argv` names, and say what it wrote. |

## `sincpro_framework.entrypoints.adapters.cron`

| Name | What it is |
|---|---|
| `Cron` | A cron: its registry injects every dependency it has, as a bus does for its Features; `run` is what happens at each tick. |
| `CronGateway` | The orchestrator of one or more `Crons`: a clock looks, it claims and runs what is due. |
| `CronProcess` | Context: never forked — a forked child inherits the parent's database connections — so `context` is `spawn` or `forkserver`. |
| `CronRuns` | The once-per-tick guard, and the record the next tick is decided from. |
| `CronStatus` | What `CronGateway.status()` answers per cron — a health page, an admin screen. |
| `Crons` | Parameterize with the bounded context's `CronDependencyContextType` so `deps` is typed, the way a bus is `UseFramework[DependencyContextType]`. |
| `InMemoryRuns` | The record of runs in a dict, behind a lock — the default of a `CronGateway` given no `runs`. |
| `KeyValueRuns` | The record of runs in a `KeyValueStore` the replicas share — one key per claimed run, two pointers per cron. |
| `Missed` | What happens to ticks that passed while nothing ran — a deploy, an outage. `SKIP`, `RUN_LATEST`, `RUN_ALL` |
| `Overlap` | What a tick does while the previous run of its cron has not finished. `SKIP`, `ALLOW` |
| `Run` | One claimed tick — a DTO because the shared record stores it as JSON. |
| `RunOutcome` | How a claimed tick ended — `SKIPPED` when it was claimed but not run, because the previous run still held the cron (`overlap=SKIP`). `SUCCEEDED`, `FAILED`, `SKIPPED` |
| `Tick` | The run in progress: which cron, and the tick it answers. |
| `interaction_sweeps` | A cron registry with one cron per interaction `bus` registered, each sweeping it `every` — named `<bus>.<Class>.sweep` in runs, logs and status. |

## `sincpro_framework.entrypoints.adapters.fastapi`

| Name | What it is |
|---|---|
| `BusCall` | `await call(dto)` — the bus's answer, or its failure raised as itself. |
| `FastApiWire` | The REST wire's port on FastAPI: what it derives, what it refuses, what it builds. |
| `IDEMPOTENCY_KEY` | The bus context's key for a request key a transport received (REST's `Idempotency-Key`). |
| `IdempotencyKeyMissing` | A use case that runs once, whose Command says nothing of what identifies it, called without an `Idempotency-Key` header — answered 400: the retry could not be told from a new request. |
| `PROBLEM_JSON` | The media type of a problem (RFC 9457). |
| `Problem` | RFC 9457 problem details, with the extensions every wire carries. |
| `ProblemError` | One field the request got wrong — `pointer` addresses it in the DTO (`#/total`). |
| `ProblemMiddleware` | Answers, as a problem, what no exception handler did — a failure a bus raised, whatever its class — without letting it reach Starlette's server-error middleware, which logs it a second time and answers plain text. |
| `RequestContext` | What of a request reaches the bus besides the DTO and the credentials. |
| `acting_credentials` | Who the request says is calling — read, never checked: the bus's `AccessControl` authenticates them, in the thread that runs the use case. |
| `bus_call` | A FastAPI dependency answering `call`: `await call(dto)` runs `dto` on `bus` the way every generated route does — on the bus's async threads: its own (`async_threads=`), or the process's (`SINCPRO_FRAMEWORK_ASYNC_THREADS`). |
| `install_problem_handlers` | Every failure of `app` answered as a problem, and its document saying so. |
| `operation_extra` | `openapi_extra` of the operation answering `command` on `bus` — its `security`, what it requires (`x-sincpro-requires`), what tenancy does with it (`x-sincpro-tenancy`), the schemes it names, whether it runs once. |
| `problem_of` | The answer to `error` (`_answered`), told inside the context the request carried — in its language: the `lang` it carried, else the first of its `Accept-Language`. |
| `problem_responses` | `responses=` of the operation answering `command` on `bus`: every problem it can answer, as `application/problem+json` — `errors` adds the domain errors it declares. |
| `request_context` | The `Idempotency-Key`, the W3C trace headers, the identity of the request and the context the caller carried (`baggage`, `sincpro-context`). |

## `sincpro_framework.entrypoints.adapters.grpc`

| Name | What it is |
|---|---|
| `GrpcWire` | gRPC's `Wire`: derives the AIP names, refuses what cannot be served, builds the method table `GrpcGateway` serves. |

## `sincpro_framework.entrypoints.adapters.grpc.client`

| Name | What it is |
|---|---|
| `GrpcClient` | One channel to a sincpro gRPC gateway. |

## `sincpro_framework.entrypoints.adapters.grpc.wire`

| Name | What it is |
|---|---|
| `framework_interceptors` | What a project's own `grpc.server(...)` adds to run hand-written servicers as the gateway runs its own: the deadline pre-check and a call log. |

## `sincpro_framework.entrypoints.adapters.mcp`

| Name | What it is |
|---|---|
| `McpTool` | One tool as the wire built it — what `McpGateway.server()` registers on FastMCP, and what a project registers on a server of its own. |
| `McpWire` | Tools from a resolved surface. |
| `tool_name_of` | The tool name a DTO derives — its name without a leading `Command` / `Query`, snake_case (`CommandIssueInvoice` → `issue_invoice`), the same rule JSON-RPC names its operations by (`rpc.wire.operation_name`) — derived here, since no entrypoint imports another. |

## `sincpro_framework.entrypoints.adapters.queue`

| Name | What it is |
|---|---|
| `DEAD_LETTER_FROM` | The header of a dead letter that says which channel it comes from. |
| `DEAD_LETTER_KIND` | The header of a dead letter that says which kind of failure sent it there. |
| `DEAD_LETTER_REASON` | The header of a dead letter that says why it is one. |
| `DeadLetterBy` | Where a dead-lettered delivery goes — `QueueOptions.dead_letter_by` overrides the broker's default. `CHANNEL`, `NATIVE` |
| `InboxCompletion` | When the inbox marks a delivery done — both are valid, the project chooses. `AFTER_THE_RUN`, `WITH_THE_RUN` |
| `QueueOptions` | How the queue wire settles — `None` is the broker's default (`flavours`). |
| `QueueWire` | The queue wire on one broker — a FastStream one, or another `Broker` such as `SqsBroker`. |
| `RetryBy` | How a delivery the verdict retries is carried back — `QueueOptions.retry_by` overrides the broker's default. `NACK`, `REPUBLISH` |
| `Settlement` | How one delivery is settled with the broker — the rows of the table above. `ACK`, `REPLAY`, `SKIP`, `RETRY`, `DEAD_LETTER` |
| `SqsBroker` | Amazon SQS behind the shape of a FastStream broker — `subscriber`, `publish`, `start`, `stop` — so `QueueGateway` subscribes and settles on it as on Kafka or RabbitMQ. |
| `Subscription` | One subscription the wire registered: a channel, a consumer group, and what it runs by message type — one Command, or the events heard in that group, each by every context of this process that hears it there. |
| `Verdict` | How one delivery was settled, and why — what `QueueGateway.consume` answers. |
| `by_envelope_source` | The CloudEvents `source` — trustworthy only inside one trust boundary: any client that can publish can write the header. |
| `by_name` | The default `channel_of_name`: an event is heard on the channel its name is. |
| `inbox_key` | The key one context's run of one message is claimed under — a message id is unique only per producer, so the producer is part of it. |
| `queue_name` | The SQS queue a channel is read from: every character SQS does not take becomes `-`, a `.fifo` ending stays. |
| `rabbit_user_id` | RabbitMQ's `user-id` property, which the broker validates against the connection's user — a producer cannot claim another's. |

## `sincpro_framework.entrypoints.adapters.rpc`

| Name | What it is |
|---|---|
| `JsonRpcWire` | The JSON-RPC wire — derivation, the wire's refusals, and the served surface. |
| `RpcSurface` | What the JSON-RPC wire serves: the methods by name, the limits, the OpenRPC document (built once, on first use) — what `dispatch` runs against. |
| `dispatch` | Answer one JSON-RPC body — the path the gateway's own route runs, for a route of the project's under any framework. |
| `http_status` | The HTTP status and headers a reply is sent with: 204 for nothing, 413 / 415 for a limit, 401 + `WWW-Authenticate` for a lone unauthenticated request, else 200 — a JSON-RPC error is still a 200. |
| `is_json_media_type` | Whether a `Content-Type` is one a JSON-RPC body may be sent as — its parameters ignored. |
| `operation_name` | `CommandIssueInvoice` → `issue_invoice`; a name that is only `Command` stays itself. |

## `sincpro_framework.entrypoints.desktop`

| Name | What it is |
|---|---|
| `BackupFacts` | What a backup is. |
| `BackupFolderMissing` | The folder of the backups is not there: nobody chose one, or its disk is not connected. |
| `BackupIsNewer` | A later version of the program wrote that data: this one does not know it. |
| `BackupRefused` | A backup that was not made, or not restored. |
| `BackupWithoutRoom` | There is no room for it on a disk. |
| `DesktopApplication` | An application whose backend, screens and data live on one machine. |
| `DesktopBackup` | A backup, and the file it is in. |
| `DesktopBackups` | The backups of one installation. |
| `DesktopDatabase` | A `Database` in the data folder of this installation, with what a server does by itself and one file on a customer's machine has to be asked for. |
| `DesktopFolders` | The data folder of this installation, and what is where inside. |
| `DesktopProgram` | A program in another language, which the manifest declares and the package brings. |
| `NotABackup` | The file is not a backup of this program, or it is not whole. |
| `UnknownInstallation` | Something asked where this program stores its data, and nobody said. |
| `UnknownProgram` | A program in another language that the manifest does not declare. |
| `desktop_backups` | The backups of this installation: everything the customer saved, on another disk. |
| `desktop_folders` | The folders of this installation. |
| `desktop_program` | The program the manifest calls `name`. |

## `sincpro_framework.entrypoints.domain.resources`

| Name | What it is |
|---|---|
| `resource_route` | Where `dto` is served under `base`: what its handler says for it, else the table by its role, else an action of the resource — each fixed segment renamed by `segments`. |

## `sincpro_framework.entrypoints.service_client`

| Name | What it is |
|---|---|
| `OperationFailed` | The service answered a failure: `problem` is what it said of it — its `kind`, its stable `reason`, the `next_step`, the fields it refused (`errors`). |
| `ServiceClient` | One service, reached at its base URL. |

## `sincpro_framework.entrypoints.services.route_table`

| Name | What it is |
|---|---|
| `routes` | Every operation the gateways serve, sorted by path then method: where a client reaches it (`addresses`), the DTO and the handler that answers it, who may call it and what it is for its entity. |
| `table` | The lines as aligned columns under their names. |

## `sincpro_framework.event_driven`

| Name | What it is |
|---|---|
| `ATTEMPTS_HEADER` | How many times this message was already tried — written by the gateway when it retries by publishing a copy, read with the broker's own delivery count. |
| `AsyncPublisher` | `Publisher` for an `async def` caller — `aput` instead of `put`, the same rules. |
| `AsyncSubscriber` | `Subscriber` for an `async def` caller — each bus through its `get_async_bus()`. |
| `BackgroundQueue` | Another process consumes: `start()` spawns it with the subscriber `build_subscriber` answers, `put` hands the event over and returns, `stop()` lets it finish and waits. |
| `Broker` | What the queue wire and a broker queue use of a broker. |
| `Delivery` | One message as a broker handed it over, and how it is settled. |
| `EVENT_HEADER` | The event's wire name, so a channel several events share still routes each to its class. |
| `Envelope` | What a message says about itself: which occurrence (`id`), who produced it (`source`), what it is (`type`), about which entity (`subject`), when (`time`), and the chain it belongs to (`correlationid`, `causationid`) — every field optional, since a message of a producer that writes no envelope is still consumed. |
| `Forwarded` | How one message went: delivered at a moment after some attempts, or failed — set aside when it never can go. |
| `Forwarding` | Holds a publisher's messages and forwards them in order, on a thread of its own. |
| `ForwardingHook` | Told of every message a forwarding delivered and of every attempt that failed — to stamp where it is stored, to count, to alert. |
| `HEADERS_ATTRIBUTE` | The one message attribute the headers travel in on Amazon SNS and SQS, as JSON — written by the Amazon queues, read by the SQS wire. |
| `Publisher` | Puts messages into a queue — what a Feature holds to tell whoever listens. |
| `Queue` | What a publisher puts into. |
| `Subscriber` | Hands an event to every bus, of the ones given, that answers its wire name. |
| `SyncQueue` | The subscriber answers in the same call. |

## `sincpro_framework.event_driven.adapters.aws`

| Name | What it is |
|---|---|
| `EventBridgeQueue` | A `Queue` putting each event on an EventBridge bus, for its rules to route. |
| `SnsQueue` | A `Queue` publishing each event to one SNS topic — fan-out to every subscription. |
| `SqsQueue` | A `Queue` sending each event to one SQS queue — one consumer group reads it. |

## `sincpro_framework.event_driven.adapters.faststream`

| Name | What it is |
|---|---|
| `FASTSTREAM_MISSING` | What is said when the extra is not installed. |
| `FastStreamQueue` | A `Queue` publishing onto a FastStream broker, from synchronous or async code. |
| `as_json` | The default body: a `DomainEvent`'s or a `DataTransferObject`'s own JSON; refused, naming `serializer=`, for anything else. |
| `by_event_name` | The default channel: the message's wire name — `billing.InvoicePaid` on its own topic; refused, naming `channel_of=`, for a message that has none. |
| `keyed_by_partition` | Kafka: the event's `partition_key` as the message key — its entity, or what the event belongs to (a message's conversation) — so those events stay in order. |

## `sincpro_framework.exceptions`

| Name | What it is |
|---|---|
| `ClientError` | The caller's: what it sent is wrong — a request that does not validate, a criteria that cannot be answered, a record that is not there, missing credentials. |
| `FailureKind` | What a failure is, whatever the wire — each wire answers it with its own code, so a client of any of them tells the same things apart. `INVALID`, `UNAUTHENTICATED`, `PERMISSION_DENIED`, `NOT_FOUND`, `CONFLICT`, `IN_PROGRESS`, `KEY_REUSED`, `DOMAIN`, `EXHAUSTED`, `UNAVAILABLE`, `UNKNOWN_OUTCOME`, `INTERNAL` |
| `OutcomeUnknownError` | The call was sent and no answer came back: it may have run. |
| `ProgrammingError` | The developer's: the code or its configuration uses the framework against its contract — a DTO registered twice, an extension that cannot work, a write where none is allowed. |

## `sincpro_framework.infrastructure.aws`

| Name | What it is |
|---|---|
| `aws_client` | `given`, or boto3's default client of `service` — refused with the extra to install when boto3 is not there. |

## `sincpro_framework.infrastructure.circuit_breaker`

| Name | What it is |
|---|---|
| `CircuitBreaker` | A named breaker around one dependency — its state held in a store, not the object. |
| `CircuitOpen` | The dependency the circuit guards failed too often: the call was not made. |
| `CircuitState` | Where a circuit stands, as `CircuitBreaker.state()` reads it off the store — for a health page, a metric or a test; a call never needs it, `admit` decides on its own. `CLOSED`, `OPEN`, `HALF_OPEN` |

## `sincpro_framework.infrastructure.http_client`

| Name | What it is |
|---|---|
| `HttpClient` | One service this one depends on, called over HTTP — see the module. |
| `HttpOutcomeUnknown` | A gateway on the way gave up on a write — 502, 504 —: the service may have done it. |
| `HttpServiceUnavailable` | The service said it cannot attend for now — 429, 502, 503, 504. |
| `HttpStatusError` | The service answered a failure: `response` is what it said, `status` its code. |

## `sincpro_framework.infrastructure.rate_limiter`

| Name | What it is |
|---|---|
| `RateLimited` | The caller asked more often than its limit allows: the call was not made. |
| `RateLimiter` | At most `limit` calls every `per` — counted for everyone, or per value of the context's key `by` — where the running context stores its leases. |

## `sincpro_framework.infrastructure.retry`

| Name | What it is |
|---|---|
| `Retry` | Running again what failed in a way worth running again as it is. |

## `sincpro_framework.interactions`

| Name | What it is |
|---|---|
| `ClientPresent` | One client still beating: whose it is, what it last said, and when. |
| `Concurrency` | What a write does with the version the client read. `VERSIONED`, `LATEST`, `MERGE` |
| `HeartbeatCall` | The generated `heartbeat`: which client is here, and a short token of what it is doing. |
| `Interaction` | One place for a process several calls build: its state, and every operation on it. |
| `InteractionAnswer` | What every operation of an interaction answers: the state every client shares after the call, and what the method itself returned. |
| `InteractionBusy` | Another write of this interaction held its turn longer than the class's `turn_timeout`: retry once it ends. |
| `InteractionChange` | What a stored write did to an interaction. `STARTED`, `CHANGED`, `SIGNALED`, `RELEASED` |
| `InteractionCommand` | A call that may write the interaction. |
| `InteractionDeclaration` | One class's state, operations and settings, as its body declared them. |
| `InteractionEvent` | One stored write of an interaction: which class (`entity_type`, `sales.BuyTicket`) and id (`entity_id`), the version it left, the method that ran, the top-level fields of the state it changed, and who did it (`actor`). |
| `InteractionListing` | The owner's open interactions of one class — not expired, not released —, the most recently written first: how a second device finds what the first one started. |
| `InteractionMethod` | One operation: the class's method (`None` when the base answers it), the DTO it takes, and the answer the contract publishes for it. |
| `InteractionNotFound` | The id names no interaction of this owner: never started, another owner's, or expired. |
| `InteractionQuery` | A call that only reads the interaction — `read`, `presence`, or a method of the class whose DTO extends it. |
| `InteractionRead` | The generated `read`: the state every client sees now — read again when the topic its answer names is told a change (`ChangeNotice`). |
| `InteractionRefused` | `may_join` said no: this caller does not take part in this interaction. |
| `InteractionWrite` | One stored write, as the generated `history` answers it: the version it left, the method, what it did, who did it, when, and the top-level fields of the state it changed. |
| `MethodKind` | What a call does to the stored interaction. `START`, `WRITE`, `RELEASE`, `READ`, `HEARTBEAT`, `PRESENCE`, `LIST`, `HISTORY` |
| `OnExpired` | What a `start` that names an expired interaction does. `RESTART`, `REFUSE` |
| `OpenInteraction` | One open interaction of the owner: what a client needs to join it. |
| `Sweep` | Whose expired interactions a sweep gives back. `EVERY_OWNER`, `OWNER_IN_PLAY` |
| `TransitionNotAllowed` | The class's `transitions` do not list this method for the status the state is in. |
| `Turns` | Whether two writes of one interaction may run at the same time. `ONE_AT_A_TIME`, `CONCURRENT` |
| `find_problems` | What the interactions `bus` registered declare that will hurt, one sentence each. |

## `sincpro_framework.introspection`

| Name | What it is |
|---|---|
| `DtoMetadata` | One DTO registered on the bus, as a Feature or ApplicationService input. |
| `DtoName` | The name of a DTO's class: `CommandIssueInvoice`. |
| `FeatureOrAppServiceMetadata` | One Feature or ApplicationService registered on the bus. |
| `OperationDescription` | One Command the bus executes: its name, its input model, what it answers, and the description its handler gives. |
| `Role` | What an operation is for the entity it belongs to — what a client builds a screen from without being told a route: the list is its `search`, the record its `get`, the form its `edit` and `preview`, the button that removes it its `delete` — or its `archive` to a trash, `restore` from it and `purge` of it —, the history its `events`, the download of all of it its `export`, the other buttons its `command`s. `GET`, `GET_MANY`, `LITERAL_SEARCH`, `SEARCH`, `EVENTS`, `PREVIEW`, `EDIT`, `DELETE`, `ARCHIVE`, `RESTORE`, `PURGE`, `EXPORT`, `COMMAND` |
| `app_services` | ApplicationService registry keyed by DTO name, described. |
| `built_bus` | The generation answering now — brought up to date first, when something was registered after it was built. |
| `describe` | What answers `command` on this bus: the handler that runs, what it replaced, and the interceptors around it. |
| `dtos` | DTO classes keyed by name, feature and application service DTOs both included. |
| `entity_tags` | Tags the Feature, ApplicationService or Command it decorates with the entities it concerns, and returns the class as it is. |
| `export_metamodel` | Write the metamodel of `bus` to `path` as JSON — keys sorted, indented, ending in a newline, so the same code writes the same bytes and a diff shows only what changed — and answer its version. |
| `features` | Feature registry keyed by DTO name, described. |
| `metamodel_of` | Every model `bus` reaches, the operations a client calls, and the version of the whole — of the `operations` named (their Commands' class names), when a wire publishes only what it exposes. |
| `operations_of` | Every operation of the bus — built now if it was not yet; a reference is described from its registrations. |
| `role_of` | What the operation answering `dto` is for its entity, read off the DTO's type. |

## `sincpro_framework.observability`

| Name | What it is |
|---|---|
| `ComponentStatus` | Whether one backend came up, and why not when it didn't. |
| `Observability` | Who this bus is, which backends came up, and how it reports what happens. |
| `ObservabilityIdentity` | Who is emitting: the deployed artifact, its version, and the bus inside it. |
| `ObservabilityStatus` | Probe of both backends, read from ``framework.observability.status``. |
| `ProcessObservability` | What the transport needs, and nothing a bounded context already has. |
| `SpanValue` | What an attribute may be handed. |
| `Traces` | What a use case puts on its own span — declared on the class, or by hand in `execute`. |
| `field_path` | A reference to `cls`'s fields — see the module. |
| `process` | What a transport asks of the process, whatever bus runs in it: who it is, a tracer, the span that is running. |
| `trace_carrier` | The trace that is running right now, as W3C headers — `{'traceparent': '00-…'}`, and empty when nothing is tracing or OpenTelemetry is not installed. |
| `traces` | What a use case says about itself, on its own span. |
| `within_trace` | Runs the block inside the trace the carrier names, so what the consumer does lands under the span that published — one trace across the process boundary instead of two unrelated ones. |

## `sincpro_framework.observability.http`

| Name | What it is |
|---|---|
| `configure_process_logging` | Every line the process writes in the framework's format, on the trace of the request — uvicorn's, httpx's, any library's through the standard `logging`. |
| `http_middleware` | `app` with one JSON line and one span per request — the host's one line. |

## `sincpro_framework.observability.metrics`

| Name | What it is |
|---|---|
| `InMemoryRecorder` | Every measurement held in memory, behind one lock — sums per series, observations as lists; read back with `totals`, `observations`, `names` and `instrument`. |
| `Instrument` | One metric: its name, what it counts in, and the labels every measurement carries. |
| `InstrumentKind` | The three kinds every backend has — a sum that only grows, one that moves both ways, and a distribution. `COUNTER`, `UP_DOWN`, `HISTOGRAM` |
| `Metrics` | The process's metrics: what use cases declare, and which recorder takes it. |
| `Recorder` | A metrics backend — two methods, one per kind of instrument; see the module. |
| `metrics` | What a use case measures, declared on it, and which recorder takes it. |

## `sincpro_framework.observability.metrics.adapters.prometheus`

| Name | What it is |
|---|---|
| `PrometheusRecorder` | Records into `prometheus_client` metrics on one registry, and answers the scrape (`exposition`, `asgi_app`, `serve`). |

## `sincpro_framework.observability.metrics.testing`

| Name | What it is |
|---|---|
| `RecorderContract` | The rules a `Recorder` follows — methods `check` runs in order; see the module. |

## `sincpro_framework.plugins.auth`

| Name | What it is |
|---|---|
| `AccessCall` | What a rule is asked about: who calls, which use case, with what, on what — and the execution's context, where the runtime says the rest (the tenant, the language, the flow, what a provider or an entrance put there). |
| `AccessControl` | The one object a bounded context guards itself with — declare, authenticate, decide. |
| `AccessDeclaration` | What a use case or a hook declared: `authenticated`, or the requirements it needs, and what it does when they are missing. |
| `AccessDescription` | What `AccessControl.describe()` answers — for an admin screen, an audit, an agent writing code. |
| `AccessPolicy` | What a use case requires besides its code's declaration. |
| `AccessPolicyAdded` | A use case requires more from now on — what was added at runtime, as it now stands. |
| `AccessPolicyRemoved` | What was added at runtime to a use case removed — its code's declaration holds alone. |
| `AccessPolicyStore` | The port: the access policies, one `AccessPolicies` per scope — `None` for every tenant, a tenant for its own. |
| `AccessRefused` | A call was refused before its use case or hook ran — what it asked, and why. |
| `AdministrationPolicy` | The port: whether who acts may administer a scope, a subject, what they would give. |
| `AnyOf` | Met when one of its members is — `auth.any_of(...)`: permissions, roles, rules, any requirement — "its owner, or an admin". |
| `Assurance` | How strongly the caller proved who they are — OIDC's `acr` and `amr`, what a step-up requirement (RFC 9470) asks of an identity. |
| `AssuranceRequirement` | Met when the caller authenticated strongly enough, recently enough — `auth.assurance(...)`: a step-up (RFC 9470). |
| `AuthError` | Catch this to catch any auth refusal. |
| `AuthEvent` | Every fact auth publishes — what a project maps to its audit table, or subscribes to. |
| `AuthProvider` | The port every way of authenticating implements — see the module for the contract. |
| `ByField` | Met as the requirement the Command's own `field` names — `auth.by_field(...)`: what a use case needs depends on what it was asked. |
| `CachingRevocations` | `Revocations` whose permission versions, once read inside `cached_permission_versions()`, are answered from that read — the base of every implementation the framework ships. |
| `ClaimMapping` | Which claims say who the caller is — the defaults are RFC 9068's, an OAuth access token's. |
| `ClaimTest` | A test on one claim — equal to a value, or starting with a prefix. |
| `ClientAuthentication` | How a client proves who it is to an authorization server's endpoint — token, introspection, revocation, exchange, device authorization (RFC 6749 §2.3, RFC 7523). |
| `ConcurrentChange` | What an administrator changed was changed by another at the same moment, again and again — read it again and decide over what is there now (409). |
| `CredentialRefused` | A credential presented at the door was refused before anything ran — a token expired, forged, revoked or of another audience; `entity_id` names the provider that refused it. |
| `CredentialTransport` | Where a call's credentials came from — what `Credentials.transport` says. `HTTP`, `GRPC`, `MCP`, `QUEUE`, `SERVICE` |
| `Credentials` | What arrived with the call, normalized by the entrypoint whatever the transport — every field an `AuthProvider` may need to verify it, and nothing it has to parse out of a request. |
| `CredentialsRejected` | An authorization server refused what this service presented to get a token — its client (`invalid_client`), its scope, its grant: this service's configuration, never the caller's credentials, so never `Unauthenticated` (the caller would be told to log in again, and loop). |
| `DeclarationKind` | What a use case or a hook declared: anybody authenticated, or requirements. `AUTHENTICATED`, `REQUIRES` |
| `DelegatedAdministration` | The system and a `superadmin` anything; anyone else in their own tenant, never on themselves, and only with what they hold. |
| `EndpointUnavailable` | An endpoint auth depends on did not answer usefully — an identity provider's discovery, its keys, its token or introspection endpoint, a policy engine: unreachable, past its time, a server error, or an answer that cannot be read. |
| `EventPublisher` | Where auth hands what happened — the framework's `Publisher`, or anything that publishes. |
| `GrantRejected` | A refresh token or a device code the server no longer honours (`invalid_grant`): the grant is dropped, and consent must be given again. |
| `HexDigest` | `<prefix><hex>` of the body alone — GitHub's `X-Hub-Signature-256: sha256=…`. |
| `HttpAnswer` | What came back: a status, the headers with lower-case names, the body. |
| `HttpClient` | The port: send a request, answer what came back — any status. |
| `HttpRequest` | What is sent: method, URL, headers, body and how long to wait for the whole answer. |
| `Identity` | Who a call acts as, once a provider vouched for it — or as opened by hand. |
| `IdentityKind` | What kind of caller an `Identity` is — a person, a peer service, the system acting on its own (which every requirement admits), or nobody. `USER`, `SERVICE`, `SYSTEM`, `ANONYMOUS` |
| `IdentityMiddleware` | ASGI middleware that authenticates each HTTP or WebSocket request and runs the app inside `as_identity` of who it turned out to be. |
| `IdentityResolver` | The port: the identity, resolved further — never `None`; a resolver that has nothing to add answers it as it came. |
| `InMemoryAccessPolicies` | The requirements of this process — a test, a single replica. |
| `InMemoryRevocations` | Revocations in this process — a test, a CLI, one replica; lost when it ends. |
| `InvalidGrant` | A grant that cannot be given — a role the catalog does not declare, two roles never held together, two levels of one privilege — said to whoever administers it (400). |
| `JwsAlgorithm` | The JWS algorithms auth signs and verifies (RFC 7518) — HMAC with the standard library, the asymmetric ones with the `[jwt]` extra. `HS256`, `HS384`, `HS512`, `RS256`, `RS384`, `RS512`, `PS256`, `PS384`, `PS512`, `ES256`, `ES384`, `ES512`, `EDDSA` |
| `KeySources` | Several `KeySource`s as one, asked in the order given. |
| `KeyValueAccessPolicies` | The requirements every replica shares — `<key>` for every tenant, `<key>:<tenant>`. |
| `KeyValueRevocations` | Revocations stored as keys with a time to live, under `prefix`. |
| `MissingCredentials` | The tenant this call acts for has no credentials for the API it asked — never answered with another tenant's (403): a `PermissionDenied`, caught as one. |
| `OAuthError` | A request the authorization server refuses, as OAuth says it: a code and a description a client reads (400; `invalid_client` and `invalid_token` are 401, the caller did not prove who it is). |
| `OAuthErrorCode` | What an authorization server answers a refused request with — RFC 6749 §5.2 and §4.1.2.1. `INVALID_REQUEST`, `INVALID_CLIENT`, `INVALID_GRANT`, `UNAUTHORIZED_CLIENT`, `UNSUPPORTED_GRANT_TYPE`, `INVALID_SCOPE`, `ACCESS_DENIED`, `INVALID_CLIENT_METADATA`, `INVALID_REDIRECT_URI`, `UNSUPPORTED_RESPONSE_TYPE`, `INVALID_TARGET`, `INVALID_TOKEN` |
| `OPEN` | How a use case that declares nothing is described — in `describe()`, the manifest, OpenAPI and the logs: anyone may run it. |
| `OidcDiscovery` | Issuers' metadata, fetched through `http` and cached. |
| `PasswordRejected` | A password that cannot be taken as it came — longer than a hasher accepts (400). |
| `Permission` | Written `context.aggregate.action`: `billing.invoice.issue`. |
| `PermissionDenied` | A known identity may not do this — raised by the guard, or by a provider that wants to say why. |
| `PrivateKey` | A private key that signs one asymmetric algorithm — this service's own issuer, a client assertion, a DPoP proof. |
| `PublicKey` | A public key that verifies one asymmetric algorithm. |
| `PublicKeys` | Public keys given by hand — a partner's PEM, a JWK copied from its documentation. |
| `ResourcePolicy` | The port: which resources tokens are issued for, and which audiences are served. |
| `Resources` | A fixed list of resources, compared in canonical form. |
| `RevocationState` | What `Revocations` says about one credential of one subject, read at once. |
| `Revocations` | The port: take credentials back, and say what was taken back — atomically, on whatever store every replica shares. |
| `RoleRequirement` | Met when the identity holds one of `roles` — `auth.role(...)`: Odoo's `groups=`. |
| `Rule` | Met when `check` says so of the call — `auth.rule(...)`: whatever the project decides with the identity, the Command, the resource or the context. |
| `RuntimePolicies` | The requirements `store` holds, judged by `access` on every call. |
| `ServerMetadata` | An authorization server's metadata — the fields auth reads, and the whole document. |
| `SharedSecrets` | HMAC keys by id, all of one algorithm. |
| `SignatureScheme` | How a signature is written in a header, and what it covers. |
| `TenantSelection` | The port: the tenant a call acts in. |
| `TimestampedSignature` | `t=<unix>,v1=<hex>` of `"<t>." + body` — Stripe's shape: the moment is signed too. |
| `TrustedIssuer` | One issuer this service trusts: who it is, which audience its tokens must name, where its keys are, how its claims read, and how much clock skew is tolerated. |
| `Unauthenticated` | Who is calling is not known well enough. |
| `UnrestrictedAdministration` | Whoever is known may administer anything — the administrators are trusted, as Odoo trusts its access-rights group. |
| `UrllibHttp` | Requests sent with `urllib`, within their timeout, their answer capped at `max_bytes`. |
| `WhenDenied` | What a guarded use case or hook does when the identity lacks what it requires. `RAISE`, `SKIP` |
| `WhenUnavailable` | What a credential gets while the revocations store does not answer. `REFUSE`, `ADMIT` |
| `acting_tenant` | The tenant `identity` acts in: its own — the tenant its credential was issued for —, else the one the call names (`tenant_id` of the execution context). |
| `cached_permission_versions` | Within it, every permission version a `CachingRevocations` reads is cached — asked again, it is answered without the store. |
| `canonical_resource` | `uri` in the one form a token's `aud` carries: scheme and host lower-case, the default port dropped, no trailing slash, no fragment — the spellings a client may send of one resource compare equal. |
| `security` | The one `SecurityContext` of the process — what every wire and every test uses. |
| `select_tenants` | `selection` decides the tenant of every call the guard of `bus` lets in. |

## `sincpro_framework.plugins.auth.accounts`

| Name | What it is |
|---|---|
| `AccountLocked` | Too many failed attempts: `entity_id` — the username or key counted — locked a while. |
| `AccountUnlocked` | A lock lifted before its time — by an admin, a support desk: `entity_id` is the username or key counted. |
| `BasicProvider` | HTTP Basic credentials, verified, cached for a minute, locked when guessed at. |
| `CredentialVerifier` | The port: who a username and a password belong to — `None` when either is wrong, and the same `None` whichever was, so nobody learns which usernames exist. |
| `HashScheme` | How new passwords are hashed — every scheme is still verified. `AUTO`, `SCRYPT`, `ARGON2ID` |
| `HashedCredentials` | Usernames with their password hash and the identity they stand for — a few service accounts stored in settings. |
| `InMemoryRefreshTokens` | Refresh tokens in this process — a test, a CLI, one replica; what ended is swept. |
| `InMemorySessionAttributes` | What sessions hold, in this process — a test, a CLI, one replica. |
| `IssuedTokens` | What was handed out — its secrets as `SecretStr`, shown by no `repr`. |
| `KeyValueRefreshTokens` | Refresh tokens on a `KeyValueStore`, the live one of a session until the session ends. |
| `KeyValueSessionAttributes` | What sessions hold, on a `KeyValueStore`, one key per session. |
| `LoginAttempts` | Attempts per key, one at a time, and the lock too many failures lead to. |
| `OneTimeTokenIssued` | A one-time link issued to a subject for a purpose — a password reset, an invitation. |
| `OneTimeTokenRecord` | What a one-time token was issued for. |
| `OneTimeTokenRedeemed` | A one-time link used — once. |
| `OneTimeTokens` | Single-use tokens per purpose, on a `KeyValueStore`. |
| `PasswordHasher` | Hashes and verifies passwords in one scheme, and verifies the ones of `legacy` too. |
| `RefreshRecord` | A refresh token this service issued, stored by its digest — never the token. |
| `RefreshTokenReused` | A refresh token used again past its grace, and refused — its session revoked too when the issuer says so (`WhenReused.REVOKE_SESSION`). |
| `RefreshTokens` | The port: refresh tokens by digest, rotated atomically. |
| `ScryptCost` | scrypt's cost — N = 2**ln, r, p (RFC 7914). |
| `SessionAttributes` | The port: what a session holds on the server, by its id — stored by digest. |
| `SessionAttributesResolver` | The resolver that gives a verified identity of a session what the session holds on the server: its attributes as claims — the token's own win a clash (#336) —, and the tenant it was moved to (#481). |
| `SessionLifetime` | How long one session lives: `idle` after its last refresh, and never past `at_most` after it began — `None`, no absolute end: it lasts while it is used. |
| `SignedIn` | A session begun: the tokens `TokenIssuer.issue` handed out. |
| `SignedOut` | A session ended — a logout, the subject taken out of its tenant, its identity provider signing it out — its tokens refused from now on. |
| `SignedOutEverywhere` | Every session of a subject ended — a password changed, an account disabled. |
| `SigningKeys` | Keys by id — the last given signs. |
| `TenantMemberships` | The tenants each subject belongs to — the ones a session may switch to (`TokenIssuer.switch_tenant(...)`, `refresh(token, tenant=...)`). |
| `TenantSwitched` | A session moved to another tenant of its subject — `TokenIssuer.switch_tenant(...)` or `refresh(token, tenant=...)`: the same session, its tokens of the new tenant from now on. |
| `TokenIssuer` | Access tokens signed by `keys`, refresh tokens stored in `refresh_tokens`, taken back through `revocations`. |
| `Totp` | Time-based one-time passwords of one issuer. |
| `TotpAlgorithm` | The HMAC a code is computed with — what the authenticator app is told in the QR code. `SHA1`, `SHA256`, `SHA512` |
| `WhenReused` | What a refresh token already used gets when it is presented again — `TokenIssuer(when_reused=...)`, or per client and tenant with `TokenIssuer.when_reused_for`. `ACCEPT`, `REFUSE`, `REVOKE_SESSION` |

## `sincpro_framework.plugins.auth.client`

| Name | What it is |
|---|---|
| `AesGcmEncryptor` | AES-GCM with one key — `encrypt` and `decrypt`. |
| `ApiKeyHeader` | A fixed API key in its own header — `x-api-key` by default. |
| `BasicCredentials` | HTTP Basic (RFC 7617): a username and a password, base64 in `Authorization`. |
| `CachedTokenSource` | A token from a token endpoint, cached by `_cache_key` and fetched by `_fetch`. |
| `ClientCredentials` | A client-credentials token for one API, cached and shared. |
| `ClientSecretBasic` | `client_secret_basic`: the id and secret in `Authorization: Basic`, each form-encoded before base64 — RFC 6749 §2.3.1, which most clients forget, so a secret with a `:` or a `%` fails against a strict server. |
| `ClientSecretJwt` | `client_secret_jwt` (RFC 7523): a one-minute HS256 assertion signed with the secret — the secret never travels. |
| `ClientSecretPost` | `client_secret_post`: `client_id` and `client_secret` in the form body. |
| `DeviceAuthorization` | One device authorization, shown with `on_prompt` and polled until it is answered. |
| `DeviceAuthorizationPrompt` | What the person is shown: where to go and the code to enter. |
| `DpopProver` | A key and the proofs it signs. |
| `Encryptor` | Encrypts what a shared store holds of a secret — a token cached on Redis — and decrypts it. |
| `InMemoryOAuthGrants` | OAuth grants in this process — a CLI, a test, one replica. |
| `KeyValueOAuthGrants` | OAuth grants on a `KeyValueStore`, under digested keys, encrypted when given a `Encryptor`. |
| `OAuthGrant` | A grant this service holds from another authorization server — the refresh token, the access token it last got, when that one arrived and expires. |
| `OAuthGrantStore` | The port: where the OAuth grants this service holds live, written by compare-and-set on their `version` — two replicas refreshing at once never both store their answer. |
| `OutboundCredentialsProvider` | The headers of `sources[audience]` for a call to `audience`. |
| `OutgoingRequest` | The request credentials are asked for — what a source may sign or bind a token to. |
| `PrivateKeyJwt` | `private_key_jwt`: a one-minute assertion for the endpoint, signed with `key`. |
| `PublicClient` | A client with no secret — a CLI, a device, a single-page app: `client_id` alone. |
| `RefreshTokenSource` | The access token of a stored grant, refreshed under a lease and stored by compare-and-set. |
| `RequestSigner` | The signature header of a request's body, with `secret`. |
| `StaticToken` | A fixed token in `header`, after `scheme` when there is one. |
| `TenantTokenSources` | A `TokenSource` per tenant, resolved from a table or a function. |
| `TokenCache` | Tokens by the parameters of their grant, on the store given or the running context's. |
| `TokenEndpoint` | Grants POSTed to `endpoint` as `client`, through `http`. |
| `TokenExchange` | A token for `audience`, exchanged for the caller's own. |
| `TokenResponse` | What a token endpoint answered (RFC 6749 §5.1) — its secrets as `SecretStr`, shown by no `repr`. |
| `TokenSource` | The port: the headers an outgoing request carries to authenticate. |
| `TokenType` | The `token_type` a token endpoint may answer that this client can present — RFC 6749 §7.1, RFC 9449 (`DPoP`), RFC 8693 §2.2.1 (`N_A`, a token that is not an access token). `BEARER`, `DPOP`, `N_A` |
| `TokenTypeIdentifier` | The URIs that name a token's type in a token exchange — RFC 8693 §3: what the subject or actor token is, and what is requested. `ACCESS_TOKEN`, `REFRESH_TOKEN`, `ID_TOKEN`, `JWT`, `SAML1`, `SAML2` |
| `call_with_credentials` | `send` called with the source's headers; on a 401, once more with new ones — see `send_with_credentials`. |
| `httpx_auth` | An `httpx.Auth` adding `source`'s headers, and sending once more on a 401 — for a client and an async client alike. |
| `requests_auth` | A `requests.auth.AuthBase` adding `source`'s headers, and sending once more on a 401. |

## `sincpro_framework.plugins.auth.common.domain`

| Name | What it is |
|---|---|
| `exceptions` | What auth raises, by the layer that failed — the framework's own bases, so every wire answers each kind without knowing auth: |

## `sincpro_framework.plugins.auth.grants`

| Name | What it is |
|---|---|
| `Assignment` | A role given to a subject in a tenant — until `valid_until`, when it is temporary. |
| `CatalogDescription` | The whole catalog for a screen — Odoo 20's `view_group_hierarchy`: categories → privileges → roles, and the roles that belong to no privilege. |
| `Category` | A section of the screen where roles are chosen — Odoo's `ir.module.category`. |
| `Entitlement` | What a tenant bought: the permissions it `gates` are granted only to its tenants. |
| `EntitlementWithdrawn` | A tenant no longer has an entitlement. |
| `GrantAction` | What an administrator is about to do — what a rule of `@grants.allow` reads. `ASSIGN`, `UNASSIGN`, `SET_LEVEL`, `ENTITLE`, `WITHDRAW`, `DEFINE`, `REMOVE` |
| `GrantCatalog` | The roles a service declares, their closure, their levels and what they grant. |
| `GrantChange` | What an administrator is about to change, and who. |
| `GrantResolver` | An `IdentityResolver` over a catalog — a `GrantCatalog`, or `TenantCatalogs` with the roles defined at runtime — and, given one, a `GrantSource`. |
| `GrantSource` | The port: what a subject holds in a tenant. |
| `GrantStore` | A `GrantSource` the service writes — assignments and entitlements, stored as given. |
| `Grants` | Roles held per tenant, resolved per call, administered at runtime. |
| `InMemoryGrants` | Assignments and entitlements in this process — a test, a CLI, one replica. |
| `InMemoryRoleDefinitions` | The roles of this process — a test, a single replica. |
| `KeyValueGrants` | Assignments and entitlements on a `KeyValueStore`, under `prefix`. |
| `KeyValueRoleDefinitions` | The roles every replica shares — `<key>` for every tenant, `<key>:<tenant>` for one. |
| `LevelChanged` | The one level a subject holds of a privilege — `level` empty for no access. |
| `Privilege` | One choice on that screen: which level of it a person holds, or none (`placeholder`) — Odoo 20's `res.groups.privilege`. |
| `Role` | What a role grants and which roles it implies — Odoo's group with its `implied_ids`. |
| `RoleAssigned` | A role given to a subject in a tenant — until `valid_until`, when temporary. |
| `RoleChanged` | A role defined at runtime changed — its whole shape now, and before. |
| `RoleDefined` | A role defined at runtime — new: its whole shape. |
| `RoleDefinition` | A role as data: the catalog keys of what it implies, the key of its privilege. |
| `RoleDefinitions` | The port: the roles defined at runtime, one `DefinedRoles` per scope — `None` for every tenant, a tenant for its own. |
| `RoleMapping` | The roles a token carries, named as the catalog names them. |
| `RolePermissions` | A table of roles to permissions, with implied roles — resolved transitively. |
| `RoleRemoved` | A role defined at runtime removed — its holders' assignments grant nothing from now. |
| `RoleUnassigned` | A role taken back from a subject in a tenant. |
| `ScopeLimit` | What a token's scopes allow, as permission patterns — a client acting for a person never does more than its scopes say, whatever the person may. |
| `SubjectGrants` | What a subject holds in a tenant, as a store records it: the roles assigned, and what the tenant is entitled to — `None` when the store records no entitlements. |
| `TenantEntitled` | A tenant has an entitlement from now on — what it bought. |

## `sincpro_framework.plugins.auth.server`

| Name | What it is |
|---|---|
| `ApiKey` | Who a key stands for — never the key itself, which only its `digest` remembers. |
| `ApiKeyProvider` | An `AuthProvider` that vouches for a caller presenting an API key from `store`. |
| `ApiKeyStore` | The port where the keys live — `find` and `save` by digest; issuing and revoking come with it. |
| `AuthZenEngine` | An OpenID AuthZEN Policy Decision Point: `/access/v1/evaluation` and `/evaluations`. |
| `AuthorizationCode` | What a code stands for: the request it answers, and who signed in and how. |
| `AuthorizationCodeGrant` | The authorization code grant. |
| `AuthorizationRequest` | What a client asked for at `/authorize`. |
| `AuthorizationServer` | Every capability of an OAuth authorization server — compose fewer for a server that serves fewer. |
| `AuthorizationServerCore` | An authorization server's name, its token issuer, its clients and its policy. |
| `AuthorizationServerEndpoint` | An endpoint of the authorization server, by the name its URL is given to `metadata`. `AUTHORIZATION`, `TOKEN`, `REGISTRATION`, `REVOCATION`, `JWKS` |
| `AuthorizationServerMetadata` | The authorization server metadata document. |
| `CertificateProvider` | Callers by the client certificate they presented. |
| `ClientAuthMethod` | How a client proves itself at the token endpoint — RFC 7591 §2. `NONE`, `CLIENT_SECRET_BASIC`, `CLIENT_SECRET_POST` |
| `ClientRegistration` | Dynamic client registration. |
| `ClientRegistries` | Several registries as one: the first that knows a client answers; a registration is saved in the first. |
| `ClientRegistry` | The port: the clients by their id. |
| `CodeChallengeMethod` | How a PKCE challenge is derived from its verifier — RFC 7636 §4.2. `S256`, `PLAIN` |
| `DpopProofs` | The proofs a resource server checks. |
| `GrantType` | How a client obtains tokens — the grants this authorization server knows. `AUTHORIZATION_CODE`, `REFRESH_TOKEN` |
| `InMemoryApiKeys` | An `ApiKeyStore` in a dict — for tests, and for a process issuing its keys at start. |
| `InMemoryOAuthClients` | Clients in this process — a test, one replica, a fixed list given at start. |
| `IntrospectionProvider` | Opaque bearer tokens, introspected and cached by digest. |
| `Jwks` | An issuer's published key set, fetched, cached, refetched for a key it does not hold. |
| `JwtProvider` | Bearer JWTs of the issuers given, verified and mapped; the identities resolved further. |
| `KeyValueOAuthClients` | Clients on a `KeyValueStore`, one key each, stored until replaced. |
| `MetadataDocumentClients` | Clients whose `client_id` is the https URL of their metadata document — fetched, checked and cached on a `KeyValueStore` (the running context's when none is given). |
| `OAuthClient` | A client of the authorization server, as it was registered. |
| `OpaEngine` | Open Policy Agent: `POST /v1/data/<path>` with the decision's input; `result: true` allows, anything else — an undefined rule included — refuses. |
| `OpenFgaEngine` | OpenFGA: a permission is a relation of the subject to the resource (`check`), many at once (`batch-check`), and the records it may read are the objects it relates to (`list-objects`). |
| `PendingAuthorization` | An authorization waiting for the person to sign in — what the project's login page shows, by its `id`, and completes or denies. |
| `PkcePolicy` | Which clients must prove their requests with PKCE. `REQUIRED`, `PUBLIC_CLIENTS`, `OPTIONAL` |
| `PolicyEngine` | The port: may `identity` do `permission` on `resource`, in `context`. |
| `PolicyEngineProvider` | `provider` authenticates; `engine` decides. |
| `ProtectedResource` | The resource's identifier and the authorization servers that issue tokens for it. |
| `RefreshTokenGrant` | The refresh token grant. |
| `RegisteredClient` | A client just registered, and its secret — shown once, `None` for a public client. |
| `ResolvingProvider` | `provider`, its identities resolved by `resolvers` in order. |
| `ServiceTokenProvider` | An `AuthProvider` that both issues the service token a call carries out and verifies the one a call carries in. |
| `SignatureProvider` | Requests signed with one of `secrets` in `style`, vouched for as `subject`. |
| `StaticProvider` | An `AuthProvider` over a fixed table of bearer token to identity. |
| `SystemCalls` | What a call made as the system (`as_system`) carries to a peer — both are valid, the project chooses. `STAY`, `CROSS` |
| `TokenRevocation` | Revocation of an access or a refresh token. |
| `WhenUnproven` | What a bound token gets when this service cannot verify the binding: no `dpop=` was given, or the connection brought no certificate. `ADMIT`, `REFUSE` |
| `api_key_digest` | The SHA-256 of `key`, in hex — what a store saves and looks a key up by. |

## `sincpro_framework.plugins.conversations`

| Name | What it is |
|---|---|
| `APP` | The channel of what was said in the application's own screens. |
| `ChangeChatMembers` | People added to the chat, people removed. |
| `ChangeMessage` | A message of the record deleted, restored, redacted, pinned or unpinned. |
| `Channel` | One way out. |
| `ChannelDeliveries` | Answers `RecordDelivery` — a provider's receipt — and `ResendDeliveries` — what never went out, sent again through the channels the project names. |
| `Chat` | A conversation of its own: its `kind`, its `name` and `topic`, who opened it, and — for a direct chat — the key of its two people (`direct_key`), held unique, so two people have one. |
| `ChatAction` | What a caller may do with a chat — what `ChatDirectory.may` is asked and `viewer_can` answers. `OPEN`, `JOIN`, `ADD_MEMBERS`, `REMOVE_MEMBERS`, `LEAVE`, `EDIT`, `ARCHIVE` |
| `ChatAnswer` | What every write on a chat answers: the chat, its members — the first ones, and how many —, and what the caller may do with it next. |
| `ChatConversation` | A chat's conversation: the one a record has — post, edit, react, pin, redact, revisions, threads, files, the timeline —, read and written by the chat's members. |
| `ChatDirectory` | The chats: opened, a direct one found or opened, members changed, edited, and the caller's list. |
| `ChatItem` | One chat of the caller's list: the chat, its summary — none before its first message —, whether something in it is unread for them, how many of their notifications in it are unread — the badge —, and how much they are told. |
| `ChatKind` | What kind of chat it is — who may join it and how much its members are told. `DIRECT`, `GROUP`, `CHANNEL` |
| `ChatList` | The chats the caller is a member of — of one `kind` when asked. |
| `ChatRole` | What an operation on chats is for the chat entity, in the contract (`x-sincpro-role`). `OPEN_CHAT`, `OPEN_DIRECT_CHAT`, `CHANGE_CHAT_MEMBERS`, `EDIT_CHAT`, `CHAT_LIST` |
| `ConversationEvents` | What a conversation does once its messages changed: who follows it, who is told and through which channels, and — with a `summary_class` — what each record's conversation is now. |
| `ConversationItem` | One conversation the caller follows: its summary, whether something in it is unread for them (its last message past their read marker), how many of their notifications in it are unread — the badge: mentions, and every post where they are told all —, and how much they are told (`NotificationLevel`). |
| `ConversationList` | The conversations the caller follows — only the ones waiting for a reply with `awaiting_only`. |
| `ConversationListing` | Answers `ConversationList`: the summaries of the conversations the caller follows. |
| `ConversationRole` | What a conversation's operation is for its record, in the contract (`x-sincpro-role`). `TIMELINE`, `POST_MESSAGE`, `EDIT_MESSAGE`, `CHANGE_MESSAGE`, `REACT_TO_MESSAGE`, `MESSAGE_REVISIONS`, `FOLLOW`, `MARK_READ`, `RECEIVE_MESSAGE` |
| `ConversationSummary` | One record's conversation as it is now. |
| `Delivery` | One notification through one channel: who it is for and where, how far it went (`status`), the provider's id (`external_id`) and how many times it was handed over. |
| `DeliveryStatus` | How a message sent through a channel goes, as the provider says it. `QUEUED`, `SENT`, `DELIVERED`, `READ`, `FAILED` |
| `EditChat` | The chat renamed, its topic changed, archived or brought back — what is left out stays as it is. |
| `EditMessage` | A message of the record says something else from now on: a new revision. |
| `EntityConversation` | A record's conversation. |
| `EventPayload` | What a message's events carry of what it says. `FULL`, `REFERENCE` |
| `FollowConversation` | The caller follows the conversation, told what `level` says — every post, only what names them, or nothing —, or stops following it with `following=False` (the answer's subscription is then none). |
| `Inbox` | The caller's notifications. |
| `MarkConversationRead` | The caller read the record's conversation up to the message `last_read`. |
| `MarkNotificationsRead` | The caller read these notifications — every unread one when `ids` is empty. |
| `Message` | What somebody said about a record — or in a conversation of its own, which is a record like any other. |
| `MessageAction` | What a caller may do on a conversation — what `may` is asked and `viewer_can` answers. `POST`, `POST_INTERNAL`, `READ_INTERNAL`, `EDIT`, `DELETE`, `RESTORE`, `REDACT`, `PIN`, `UNPIN`, `REACT`, `RECEIVE` |
| `MessageAnswer` | What every write on a message answers: the message as the reader sees it, and what the reader may do with it next (`viewer_can`) — the buttons a screen shows. |
| `MessageChange` | What one `MessageEvent` says happened to its message. `POSTED`, `EDITED`, `DELETED`, `RESTORED`, `REDACTED`, `PINNED`, `UNPINNED`, `REACTION_ADDED`, `REACTION_REMOVED`, `DELIVERY_UPDATED` |
| `MessageEvent` | Something that happened to a message: its `change`, who did it (`actor`), and the content when it is a post or an edit. |
| `MessageNotFound` | The id names no message of this record the caller reads. |
| `MessageRefused` | A write the caller may not make on a conversation — the project's `may` said no. |
| `MessageRevisions` | What one message of the record said each time. |
| `Notification` | `recipient` told that a message of a record changed (`change`), by `actor`, because of `reason` — read when `read_at` is set. |
| `NotificationInbox` | The caller's notifications: `Inbox` reads them, `MarkNotificationsRead` marks them. |
| `NotificationLevel` | How much of a conversation a follower is told — Slack's and Discord's setting per conversation. `ALL`, `MENTIONS`, `NOTHING` |
| `OpenChat` | A group or a channel, opened by the caller with its first members. |
| `OpenDirectChat` | The caller's direct chat with `person` — opened the first time, the same one after. |
| `OutboundMessage` | One message for one person through one channel: who it is for, where it is sent to (`address` — an email, a phone number, a device token), and what it says. |
| `PostMessage` | A message posted about one record — or an internal note, or a reply. |
| `Quote` | The message a reply answers, as it was when the reply was written. |
| `ReactToMessage` | The caller reacts to a message with an emoji — or takes it back with `remove`. |
| `Reaction` | One emoji on a message: how many reacted with it, and who. |
| `ReadMarker` | The last message `reader` read of the record's conversation. |
| `Receipt` | What a provider said of one delivery: when it took it (`Channel.send`), and each time it tells later — delivered, read, failed. |
| `ReceiveMessage` | A message that arrived through a channel — a WhatsApp reply, an email —, said in the record's conversation by `author`, the person as the application names them (a contact's id). |
| `RecordDelivery` | What a provider tells of something it sent: the delivery it names on that channel — by our `key` (the `OutboundMessage.key` the send handed over, when the provider echoes it), else by its own id —, moved forward, never back. |
| `ResendDeliveries` | Send again what never went out — queued or failed, older than `older_than`, tried fewer than `max_attempts` times —, the oldest first, at most `limit`. |
| `ResponseChats` | A page of the caller's chats, the newest activity first, and the cursor of the next. |
| `ResponseConversations` | A page of the caller's conversations, the newest activity first, and the cursor of the next page. |
| `ResponseDeliveries` | The deliveries a call handed to their channels again. |
| `ResponseDelivery` | The delivery a receipt named, as it is after it. |
| `ResponseFollow` | The caller's subscription to the conversation, as the call left it — none once they stopped following it. |
| `ResponseInbox` | A page of the caller's notifications, newest first, the cursor of the next page, and how many are unread — the badge. |
| `ResponseNotificationsRead` | How many notifications the call marked read. |
| `ResponseReadMarker` | How far the caller read the conversation, as the call left it. |
| `ResponseRevisions` | A message, and what it said each time — its post, then every edit. |
| `ResponseTimeline` | A page of the timeline, newest first, and the cursor of the page before it — none when this is the oldest. |
| `Subscription` | `subscriber` follows the conversation of the record `subject_type`/`subject_id`, told what `level` says. |
| `SubscriptionReason` | Why a person follows a conversation — what a notification says it was sent for, as GitHub's `reason` does. `AUTHOR`, `MENTIONED`, `ASSIGNED`, `MANUAL`, `MEMBER`, `LEFT` |
| `Timeline` | A record's messages — and its own events when the response names their class — in one page, newest first; the next page is older. |
| `TimelineEntry` | One entry of a timeline: a message — with what the reader may do with it — or one of the record's events. |
| `find_problems` | What the conversations `bus` registered leave that will hurt, one sentence each. |

## `sincpro_framework.plugins.conversations.adapters.in_memory_channel`

| Name | What it is |
|---|---|
| `InMemoryChannel` | Every outbound message, in `sent`, answered `SENT` with an id of its own. |

## `sincpro_framework.plugins.conversations.adapters.tables`

| Name | What it is |
|---|---|
| `message_event_table` | The events of the messages: an event table, with the change and the record the message is about as columns — what a subscriber and a read of revisions filter by. |
| `message_table` | One row per message, as its changes left it. |

## `sincpro_framework.plugins.conversations.messages`

| Name | What it is |
|---|---|
| `ActionEmphasis` | How loud a button is drawn. `STRONG`, `QUIET` |
| `ActionsBlock` | Buttons alone. |
| `ApprovalBlock` | A decision asked for and, once taken, who took it and when. |
| `ApprovalState` | Whether a decision was taken, and which. `PENDING`, `APPROVED`, `REJECTED` |
| `AudioBlock` | A sound — a voice note — played in place. |
| `Block` | Any block, read by its `kind`. |
| `BlockAction` | A button on a card. |
| `BlockField` | One line of a card: a label and its value. |
| `BlockKind` | What a block is, so a screen picks how to draw it. `RECORD`, `ACTIONS`, `FIELDS`, `APPROVAL`, `AUDIO`, `VIDEO`, `EVENT`, `LINK`, `TEMPLATE`, `CUSTOM` |
| `BlockStatus` | The state a card shows, as a label. |
| `BodyFormat` | How a message's text is written. `TEXT`, `MARKDOWN`, `HTML` |
| `ButtonKind` | What a template's button does: answer with its id, open a link, call, or copy a value. `REPLY`, `URL`, `CALL`, `COPY` |
| `CustomBlock` | A project's own card: `type` names its renderer, `data` is what it draws, and `fallback` is the text shown where no renderer knows the type. |
| `EventBlock` | A meeting or an appointment: when, where, and the reader's answer. |
| `EventResponse` | What the reader answered to an invitation. `YES`, `NO` |
| `EventState` | Whether an event is to come, happening, over or called off. `UPCOMING`, `LIVE`, `ENDED`, `CANCELLED` |
| `FieldsBlock` | Labelled values, as a summary. |
| `LinkBlock` | A link's preview: its title, a description, an image, its site. |
| `MediaKind` | What a template opens with. `IMAGE`, `VIDEO`, `DOCUMENT` |
| `MessageContent` | The text, the files, the cards and the mentions of one message. |
| `RecordBlock` | A record as a card: its title, its status, some fields, and what can be done with it. |
| `TemplateBlock` | A message written from a template, as WhatsApp's: a header, a body with `{{values}}`, a footer, and buttons or a list of options. |
| `TemplateButton` | A button of a template: a quick reply (`id`), a link (`href`), a call (`phone`), or a value to copy (`value`) — the field its `kind` needs is required. |
| `TemplateList` | A list of options the reader picks one of, in sections. |
| `TemplateMedia` | The picture, video or document a template opens with. |
| `TemplateRow` | One option of a list. |
| `TemplateSection` | Some options of a list, under a title. |
| `TranscriptSource` | Who wrote a voice note's transcript. `ASSISTANT`, `PERSON` |
| `VideoBlock` | A video played in place, from its stored file or an outside `url`. |

## `sincpro_framework.plugins.pipelines`

| Name | What it is |
|---|---|
| `Await` | A step that waits: the run stops here until it is run again with the input's field of this name filled — what was decided, by a person or another system. |
| `FindRuns` | The runs of the pipeline `P`, the most recently started first. |
| `GetRun` | One run of the pipeline `P` — its Command — by its `run_id`. |
| `Pipeline` | The order of the steps of an ApplicationService, declared as data — and the `execute` that runs them. |
| `PipelineReads` | The Feature that answers `GetRun` and `FindRuns` for any pipeline of its bus. |
| `PipelineRun` | One run of a pipeline: what it was given and how far it got. |
| `PipelineRuns` | The runs of one owner — the values of `by`, read from a context: the tenant's by default. |
| `PipelineState` | Where a run stands as a whole — what `FindRuns(state=...)` filters by. `RUNNING`, `WAITING`, `SUCCEEDED`, `FAILED` |
| `ResponseRuns` | What `FindRuns` answers: the runs, the most recently started first. |
| `Resume` | What a run does when the same `run_id` is run again. `RESTART`, `CONTINUE` |
| `StepStatus` | Where one step of a run stands — `WAITING` only for an `Await` step. `PENDING`, `RUNNING`, `WAITING`, `SUCCEEDED`, `FAILED` |

## `sincpro_framework.plugins.runtime_use_cases`

| Name | What it is |
|---|---|
| `BusRegistry` | The generations of one bounded context's bus: the code's bus plus the stored use cases, swapped in whole when they change. |
| `InMemoryUseCases` | A `UseCaseStore` in a dict — one record per name, gone with the process. |
| `RuntimeUseCase` | A DTO: it is saved in a store and arrives from outside the process, as an HTTP body. |
| `UseCaseRefused` | A stored use case that cannot be loaded — the bus it would have joined is left as it was. |
| `UseCaseStore` | Where use cases are stored — a table, a document store, memory. |

## `sincpro_framework.plugins.tenancy`

| Name | What it is |
|---|---|
| `ActiveTenants` | The port: the tenant each person, or each of their sessions, works in. |
| `ByDeployment` | The tenant the deployment serves — one deployment per customer (`TENANT`, or `tenant` in `OTEL_RESOURCE_ATTRIBUTES`), or the one given. |
| `ByHeader` | The tenant a header names: `X-Tenant-Id: acme` — a mobile app, a script, a partner. |
| `ByHost` | The tenant a host names, by a pattern with a `tenant` group: `ByHost(r"(?P<tenant>[a-z0-9-]+)\.sincpro\.app")` — a domain per customer. |
| `BySubdomain` | The first label under `domain`: `acme.app.sincpro.com` under `app.sincpro.com` is `acme`. |
| `CachedMemberships` | `memberships` read through `cache` for `ttl` — what a subject belongs to, asked once per expiry instead of once per request. |
| `CachedTenantCatalog` | `catalog` read through `cache` for `ttl` — a tenant's record, the ids in a status, a company's branches. |
| `CloseSupportAccess` | The caller's support access to `tenant` closed now. |
| `Discriminators` | How each aggregate is partitioned — declared, inherited from `TenantOwnedMixin`, or not at all. |
| `GetTenantContext` | The caller's tenant context. |
| `IdentityMemberships` | Memberships read from the verified identity of the call in play — nothing stored, nothing administered here. |
| `IdentityTenant` | What the tenant of a verified identity says. `FIXED`, `DEFAULT` |
| `InMemoryActiveTenants` | Active tenants in this process — a test, one replica. |
| `InMemoryMemberships` | Memberships held in a dict. |
| `InMemoryTenantCatalog` | Tenants held in a dict. |
| `IsolatedRepository` | Any repository — a database's, the one in memory, an aggregate's view, a project's own — whose every call runs isolated. |
| `JoinTenant` | `subject` made a member of `tenant` with `role`; one that already is gets the new role. |
| `KeyValueActiveTenants` | Active tenants on a `KeyValueStore`. |
| `LeaveTenant` | `subject` no longer a member of `tenant`, and signed out of its sessions there. |
| `ListTenantMembers` | Who belongs to `tenant`. |
| `ListTenants` | The tenants of the catalog in one status. |
| `Membership` | A subject's place in one tenant. |
| `MembershipRoles` | The roles of a subject's memberships in a tenant — and, given the catalog, in every tenant above it. |
| `Memberships` | The tenants each subject belongs to. |
| `OpenSupportAccess` | The caller let into `tenant` for `reason`, for `minutes`. |
| `PerTenant` | One `T` per tenant, built by `build` from the tenant's record. |
| `PutTenant` | A tenant added, or changed in what this names — what is left out, or null, stays as the tenant has it, whatever a wire sends for it: a suspension names its status alone. |
| `RememberedBy` | Whose choice is remembered. `SESSION`, `SUBJECT` |
| `ResponseMembership` | A subject in a tenant, its role, and whether it is still a member. |
| `ResponseSupportAccess` | An access for support: why, until when, and whether it is open. |
| `ResponseTenant` | One tenant of the catalog. |
| `ResponseTenantContext` | Where the caller works: the tenant a write goes to, what a read sees, what it may select — `allowed` empty when nothing says (no memberships, or nobody known). |
| `ResponseTenantMembers` | The subjects of a tenant. |
| `ResponseTenantSwitched` | The caller's session, moved. |
| `ResponseTenants` | Each tenant found. |
| `Shared` | Whether a row with no tenant is everyone's — and who may write it. `NEVER`, `WHEN_EMPTY`, `READ_ONLY_WHEN_EMPTY` |
| `SupportAccess` | `subject` let into `tenant` for `reason` until `until`. |
| `SupportAccessClosed` | A support access to a tenant closed before it ended. |
| `SupportAccessOpened` | Someone of the platform let into a tenant for support (`actor`): why, and until when. |
| `SupportAccesses` | Who is let into which tenant for support, why and until when. |
| `SwitchTenant` | The caller's session moved to `tenant`, from its next call on. |
| `TENANT_FILTER` | The name the tenant filter is turned off by — `DataFilters.disabled(TENANT_FILTER)`. |
| `Tenancy` | Multi-tenancy for the buses it is put on — every step optional: |
| `TenancyDescription` | What `Tenancy.describe()` answers. |
| `TenancyEvent` | Every fact tenancy publishes. |
| `Tenant` | One tenant as the catalog knows it. |
| `TenantAdded` | A tenant the catalog did not hold was written — in the status it starts in. |
| `TenantCatalog` | The tenants a service knows. |
| `TenantContext` | The tenants one execution works in. |
| `TenantDiscriminator` | The field of an aggregate that names its tenant. |
| `TenantEnteredAcross` | A caller worked in tenants it is no member of — let in by `cross_tenant`, or by a support access: who (`actor`), where, and, for a support access, why and until when. |
| `TenantFilter` | The data filter that confines an execution to its tenants — applied by `isolated`, never registered on a store. |
| `TenantIdentifier` | One way to find the tenant of a call. |
| `TenantNotAllowed` | The caller names a tenant its memberships do not reach, or one that is not active. |
| `TenantOwnedMixin` | An aggregate that belongs to one tenant. |
| `TenantRequired` | The execution names no tenant and what it does needs one. |
| `TenantSessions` | The sessions of a subject: signed out of one tenant, moved to another. |
| `TenantStatus` | Where a tenant stands in its lifecycle — the technical state, apart from any commercial one. `PROVISIONING`, `ACTIVE`, `SUSPENDED`, `OFFBOARDED` |
| `TenantStatusChanged` | A tenant moved in its lifecycle — set up, suspended, reactivated, taken down. |
| `TenantUseCases` | The Feature that answers every built-in use case of tenancy, each overridable alone. |
| `WhenMissing` | What an isolated use case does when the execution names no tenant — auth's `WhenDenied`, for tenants. `RAISE`, `SKIP`, `SHARED` |
| `WhenUndeclared` | What a bus does with a use case that declares nothing about tenants — chosen where tenancy is put on it: `tenancy.on(bus, when_undeclared=WhenUndeclared.ISOLATE)`. `ISOLATE`, `WARN`, `IGNORE` |

## `sincpro_framework.registry`

| Name | What it is |
|---|---|
| `Registry` | One process's buses, keyed by `UseFramework.name`, in the order `add` was called. |

## `sincpro_framework.remote_execution`

| Name | What it is |
|---|---|
| `Attach` | How a host runs beside the rest of this process. `FOREGROUND`, `THREAD`, `PROCESS` |
| `ContextFailed` | The hosting service raised something this process cannot raise as itself — its class is not imported here. |
| `ContextOutcomeUnknown` | It may have run: the call was sent and no answer came back. |
| `ContextTimeout` | The hosting service did not answer before the call's deadline. |
| `ContextUnavailable` | It did not run: nobody answered where the context is hosted, the service there does not host it, or the address's circuit is open — calls that went on not reaching it stopped for a while. |
| `DTODoesNotFit` | A DTO or an answer does not fit the class that rebuilds it — a required field missing, a value of another type. |
| `HostTls` | The certificate a gRPC host serves with: PEM files by path, so a host started in a subprocess reads them too. |
| `HostedAt` | Where a bounded context is hosted: the scheme, `host:port`, each call's deadline, and — when asked for — the circuit breaker that stops calling it while it does not answer. |
| `HostedContext` | One entry of the context map: a bounded context, by its bus's name, and where it is hosted. |
| `InvalidAddress` | An address no wire can reach — it names what was written and what to write instead. |
| `OpenHost` | A host serving contexts for calling services. |
| `Scheme` | How a context is reached — the scheme of its address: grpc, grpcs, http or https. `GRPC`, `GRPCS`, `HTTP`, `HTTPS` |
| `open_host` | The internal door for `contexts` — see `OpenHostDoor`. |
| `open_host_routes` | The route that hosts `contexts` for calling services, keyed by their names — they run in this process, whatever the context map says. |
| `serve_contexts` | Host `contexts` for calling services at `address` — `host:port`, `:0` for any free port — in plaintext, or over TLS with `tls` (callers reach it at `grpcs://`). |

## `sincpro_framework.settings`

| Name | What it is |
|---|---|
| `FrameworkSettings` | The framework's own settings — the shape of `settings.framework_settings`, built at import from the framework's file and the environment. |
| `Secret` | `pydantic.Secret`, as it is. |
| `SettingDescription` | One leaf of a settings object: its dotted path, its annotation as written, its value (masked when it is a secret) and where that value came from. |
| `SettingSource` | A name to its value — `None` when the source holds none: a parameter store, a vault. |
| `SincproConfig` | Base config model |
| `build_config_obj` | Build `class_config_obj` from the YAML file at `config_path`, read at the section `sub_key` names — a dotted path reaches a section inside another (`"sincpro_payments_sdk.qr"`); no `sub_key` reads the whole document. |
| `describe_settings` | Every value of `settings`, nested sections included, by path, in declaration order. |
| `framework_settings` | The framework's own settings, built once from its file and the environment — what every `FrameworkSettings` a project builds hands its values to. |
| `load_yaml_file` | The YAML file at `file_path`, parsed with `safe_load` — no tag of the file builds a Python object. |

## `sincpro_framework.test_environment`

| Name | What it is |
|---|---|
| `AppliedMonkeyPatch` | A patch as the audit keeps it. |
| `BrokerListener` | The messages heard on a broker's channels, for a test that waits for one. |
| `BusinessRule` | A rule that always holds: answers what breaks it — empty when nothing does. |
| `BusinessRuleViolation` | A business rule the stored data breaks, and what breaks it. |
| `CallOriginal` | Runs the method: a step of `SequentialBehaviors`. |
| `DataPolicy` | What happens to the data the environment holds. `CLEAN_AFTER_EACH_TEST`, `PRESERVE_EXISTING_DATA` |
| `Dataset` | Data a test needs, created through the application's own use cases. |
| `DelayResponse` | Waits, then runs the method. |
| `DependencyCall` | One call a use case made on one of its dependencies. |
| `EnvironmentInUse` | Another test run is open on an environment that is emptied before each one. |
| `EnvironmentTarget` | Where the tests run. `LOCAL`, `CONTINUOUS_INTEGRATION`, `QUALITY_ASSURANCE`, `STAGING` |
| `ErrorKind` | The errors any dependency may raise, whatever library it stands on. `TIMEOUT`, `CONNECTION_ERROR`, `UNEXPECTED_ERROR` |
| `Execution` | One execution of a use case. |
| `ExecutionContext` | What the context held when the use case ran. |
| `ExecutionError` | What a use case raised. |
| `ExecutionNotFound` | The use case asked for did not run in this test run; the text lists those that did. |
| `ExecutionStatus` | How a use case ended. `RUNNING`, `COMPLETED`, `FAILED`, `INTERRUPTED` |
| `ExistingDataIsPreserved` | Emptying was asked of an environment whose data policy preserves what it holds. |
| `HeardMessage` | A message a `BrokerListener` heard on a channel, with the envelope it travelled in. |
| `InvalidConfiguration` | The configuration of the environment contradicts itself. |
| `InvalidMonkeyPatch` | The patch cannot be applied to that method: its text says why. |
| `Isolation` | How a test leaves the database as it found it. `EMPTY_TABLES`, `ROLLBACK` |
| `LogCall` | Runs the method and logs its arguments, its response and how long it took. |
| `LogEntry` | One line a use case logged. |
| `LogLevel` | The level `LogCall` logs a call with. `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `MonkeyPatch` | A patch on one method: a `replacement`, or a `behavior`. |
| `MonkeyPatchResponseMismatch` | What a patch answered is not what the method says it answers. |
| `Outage` | Every method of a bounded context, or of one dependency, raising the same error: the service behind it is down. |
| `PauseCall` | Stops before running the method until the test resumes `pause_name`; raises when it is not resumed in time. |
| `PauseExpired` | A paused call was not resumed in time. |
| `PythonExpression` | Answers what a Python lambda answers. |
| `PythonFunction` | Runs a whole Python function, `def replacement(…)`, with everything Python has, and `raise_error`, `write_log` and `call_original`. |
| `RaiseError` | Raises an error: an `ErrorKind`, or the name of one of the dependency's own. |
| `ReadinessReport` | Whether the tests can start, and what is missing. |
| `RemoteTestEnvironment` | The application under test, in another process. |
| `ReturnResponse` | Answers `response`, read as what the method says it answers. |
| `SequentialBehaviors` | One behavior for each call, in order; the last one for every call after. |
| `ServiceProcess` | How one process of the system is started. |
| `SqlStatement` | One statement a use case ran, without its values. |
| `StoredDataChanged` | Something was stored, changed or removed where nothing had to; the text says where. |
| `TestDataManager` | The data of a test: created before it, cleaned after. |
| `TestDatabase` | One database of the project, as its tests use it. |
| `TestEnvironment` | The application under test, in this process. |
| `TestEnvironmentConfiguration` | The declaration of a test environment. |
| `TestEnvironmentServer` | The HTTP door of one test environment. |
| `TestProxy` | The facade of the application under test. |
| `TestReport` | The evidence of a test run. |
| `TestRun` | One test, from its beginning to its end — told apart from any other by its identity. |
| `TestRunFailed` | The test passed its own checks and the environment found something else wrong. |
| `TestRunNotOpen` | Something was asked of a test run that never began, ended or expired. |
| `TestSystem` | A system's services, databases and stores, for a test running outside every one of them. |

## `sincpro_framework.test_environment.unit`

| Name | What it is |
|---|---|
| `ApiKeyStoreContract` | Inherit, answer `make_store` with a new, empty store, and run with pytest. |
| `AuthProviderContract` | Inherit, answer the four methods, and run with pytest. |
| `CodecContract` | Inherit, answer `make_codec` and `samples`, and run with pytest. |
| `EvictionContract` | Inherit, set `bound` (`None` for an unbounded one), answer `make_eviction`, and run. |
| `ExchangeRatesContract` | Inherit, answer `make_rates` with an adapter holding the rates given, and run with pytest. |
| `FakeResource` | A protected API: 200 for a token the server issued and did not revoke, else 401. |
| `FakeTokenEndpoint` | An `HttpClient` that is an authorization server. |
| `FreshnessContract` | Inherit, answer `make_freshness`, and run with pytest. |
| `GrantStoreContract` | Inherit, answer `make_store` with a new, empty store, and run with pytest. |
| `HostedContextContract` | Inherit, answer `make_context` and `calls` — `refusals` when some calls must fail — and run with pytest. |
| `IdempotencyRecordsContract` | Inherit, answer `make_records` with new, empty records, and run with pytest. |
| `ImportCycle` | Modules that import each other when they load, in import order — the last imports the first. |
| `KeyValueStoreContract` | Inherit, answer `make_store` with a new, empty store, and run with pytest. |
| `LayerViolation` | One import that breaks a layer rule — where it is, what it imports, why it is refused. |
| `ManualClock` | Time moves when the test says so: `advance(minutes=2)` makes every gateway that runs on it look at that moment. |
| `MembershipsContract` | Inherit, answer `make_memberships` with new, empty memberships, and run with pytest. |
| `NoticeChannelContract` | Inherit, answer `make_channels`, and run with pytest. |
| `ObjectStoreContract` | Inherit, answer `make_store` with a new, empty store, and run with pytest. |
| `QueueContract` | Inherit, answer `delivered`, and run with pytest. |
| `RecordingProvider` | A provider that records what it was asked — and answers what `inner` answers, or, with no `inner`, what the identity's permissions say. |
| `RecordingQueue` | A `Queue` that records every event put on it, in order, and hands it on to `then`. |
| `RefreshTokensContract` | Inherit, answer `make_store` with a new, empty store, and run with pytest. |
| `RevocationsContract` | Inherit, answer `make_revocations` with new, empty revocations, and run with pytest. |
| `ScriptedHttp` | An `HttpClient` answering what it was scripted to, and remembering what was sent. |
| `SessionAttributesContract` | Inherit, answer `make_store` with a new, empty store, and run with pytest. |
| `SettingsScopeViolation` | A module of one context reading the settings section of another, and where. |
| `TenantCatalogContract` | Inherit, answer `make_catalog` with a new, empty catalog, and run with pytest. |
| `TenantIsolationContract` | Inherit, answer `make_bus` and `seed`, and run with pytest: what one tenant holds is never answered to another — by any read of the bus, nor by one naming its record. |
| `TokenSourceContract` | Inherit, answer `make_source` and `secret_values`, and run with pytest. |
| `fresh_context` | The process level as a new interpreter has it, on `store` — a new memory by default — for the block; everything as it was once it ends. |
| `granting` | Act as a user who holds exactly `permissions` — no provider, no bus, no token. |
| `import_cycles` | Every group of modules in ``package`` that import each other when they load. |
| `layer_violations` | Imports in ``package`` that break the framework's layering conventions. |
| `override_dependencies` | Every Feature and ApplicationService of ``framework`` sees ``doubles`` inside the block. |
| `settings_scope_violations` | Readings, in ``package``, of a section of ``shape`` from a module of another context. |
| `signed_token` | A compact JWS of `claims` as an issuer would sign it — by its `key` (its algorithm and key id), or HS256 by a `secret` shared under `kid` (`SharedSecrets({kid: secret})`). |
| `unregistered_dependencies` | Each handler that declares a dependency nobody registered on ``framework`` → those names, sorted — empty when the wiring is whole. |

## `sincpro_framework.test_environment.unit.contracts.extension`

| Name | What it is |
|---|---|
| `ExtensionContract` | Inherit, name the `entity` and the `extension`, answer `make_store`, and run with pytest. |
