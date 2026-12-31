---
name: sincpro-framework-persistence
description: "Persist aggregates with sincpro_framework — Entity, IRepository capabilities, AggregateRepository, shared unit of work, Writes.SAVED/CHANGED, transactional numbering, relations, hooks, and the built-in reads of one aggregate (presentation, EntityReads with Get/GetMany/LiteralSearch/Search/DomainEvents/PreviewEntity, @compute, @check, warn_form), a form's whole life (Edit + EntityEdits: save a draft, save, discard, find it again, delete, a trash with archive/restore/purge), and importing records from CSV/JSON/Excel with their references and external keys (Import + EntityImports, ExternalKey) — and exporting them back as the CSV/Excel the import reads (Export + ExportFormat.CSV/EXCEL). Use when a task touches tables, get/save/remove/archive, repository.context(), entity_table/map_aggregates, DatabaseNumbering, aggregate mixins, or a Feature that reads one entity (get by id, get many, a select by text, a list, its event history) or edits it from a form over several requests (autosave, drafts, resume after the browser closed), or loads many records from a file (a migration, a spreadsheet, Odoo external ids) or exports them to edit and import again, or holds a conversation on a record (messages, internal notes, replies, files, cards, reactions, followers, notifications, channels — Message + EntityConversation with PostMessage/EditMessage/ChangeMessage/ReactToMessage/Timeline, ConversationEvents, NotificationInbox), in a Sincpro Python service."
---

# sincpro-framework-persistence

`sincpro_framework.ddd` is the vocabulary (aggregates, `IRepository`, hooks, events) and needs
nothing installed. `sincpro_framework.data_layer.orm` is the SQLAlchemy adapter:
`pip install sincpro-framework[sqlalchemy]`. A Feature reads and writes through `self.repository`
and never learns which database is behind it.

This skill stands alone. The framework repo also has a longer, test-backed walkthrough
(`docs/core/persistence/guide.md` in the framework repo); it is not shipped with the package.

## Context

- **Problem it solves:** one way to persist an aggregate — a plain dataclass with its rules — in a
  database, with a version check against lost updates, a unit of work for atomic writes, batched
  relations (no hidden N+1) and per-aggregate rules (hooks) that run on every write path.
- **It is not** an Active Record by default (the class never knows its table) — a context may opt
  in to `ActiveRecordMixin` so an aggregate selects its own records through the same repository
  (`docs/core/persistence/active-record.md`) —, not a generic CRUD layer
  (writes take the aggregate; the bulk doors `update_all`/`remove_all` are named for what they
  skip), and not a query language for complex reporting — joins and windows go through
  `repository.session` inside `context()`.
- **Do not use it** for data that never lives as an aggregate in this service: another bounded
  context's records are reached through that context's bus (a Command, or `Relation.bus`), and an
  external system is an adapter registered as a dependency.
- Reading lists, filters, pages and totals is `sincpro-framework-criteria`; events, change
  tracking, publishing on commit and event sourcing are `sincpro-framework-domain-events`.

## Abstractions

| Term | What it is | Kind | Import |
|---|---|---|---|
| `Entity` | Base of every aggregate: `id` (UUID v7 hex), `created_at`, `updated_at`, `version` (0 = never stored) | dataclass base | `from sincpro_framework.ddd import Entity` |
| aggregate | Your `@dataclass` subclass of `Entity`; the unit `save` takes | dataclass (yours) | your `domain/` package |
| `EntityCollection[T]` | A page of records: `items`, `count`, `cursor`, `dropped`, `meta` | dataclass (frozen) | `from sincpro_framework.ddd import EntityCollection` |
| `ValueObject(base, validate_fn, name, holds)` | Factory for a validated primitive (`Email`, `Money`); `holds=lambda v: 0 <= v <= 30` is what the value holds, checked on construction and published for clients | function | `from sincpro_framework.ddd import ValueObject` |
| `model_of` / `contract_of` | The entity compiled once (`affects`, `judged_by`, `formulas`, `fingerprint`) and what a client is published of it: JSON Schema with `x-sincpro`, in every wire's discovery document; reads answer `model_version` — see docs/core/domain.md | functions | `from sincpro_framework.ddd.metamodel import model_of, contract_of` |
| `register_facts_source` | A store of the project's own, asked what it knows of the classes it keeps (`StoreFacts`) when their contract is written; SQLAlchemy's classes are asked already | function | `from sincpro_framework.ddd.metamodel import register_facts_source, StoreFacts` |
| `IRepository` | Aggregate reads and writes, with hooks; optional capabilities are separate | port | `from sincpro_framework.ddd import IRepository` |
| `ReadsAggregates` / `WritesAggregates` / `Analyzes` / `WritesInBulk` / `Transacts` | Declare the operations a consumer actually requires; `StoreCapabilities` describes backend support | capability ports | `sincpro_framework.ddd` |
| `AggregateRepository[T]` / `DatabaseAggregateRepository[T]` | Typed view bound to one aggregate; the database view additionally exposes SQL capabilities | adapter views | `sincpro_framework.ddd` / `sincpro_framework.data_layer.orm` |
| `Repository` (orm) | The SQLAlchemy implementation; adds `context()`, `narrowed()`, `retrying()`, `statement()`/`run()`, `pivot`, `export`, `explain`, `session` | adapter | `from sincpro_framework.data_layer.orm import Repository` |
| `MemoryRepository` | Same vocabulary over a dict, for tests; `context()` commits or undoes, puts back what was not saved, `for_update` holds rows across threads; a relation is the attribute the record holds | adapter (in-memory) | `from sincpro_framework.data_layer.repositories import MemoryRepository` |
| `Database` | One engine + session factory; stamps `updated_at`/`created_by`, logs and traces every statement | adapter | `from sincpro_framework.data_layer.orm import Database` |
| `entity_table` | `Table` with the four `Entity` columns prepended | function | `from sincpro_framework.data_layer.orm import template_table` → `template_table.entity_table` |
| `TypedJson(Shape)` | Column type for a value with a shape — a model, a dataclass, `list[Line]`: validated on write, read back as the type, `jsonb` on Postgres, `None` as NULL; a migration writes the store's JSON type | column type | `from sincpro_framework.data_layer.orm import TypedJson` |
| `ByTenant[T]` | A value per tenant (Odoo's company-dependent: a cost, an account per company): `cost: ByTenant[Decimal] = field(default_factory=ByTenant[Decimal])` + `Column("cost", TypedJson(ByTenant[Decimal]))`; `.current` is the tenant in play's (the default where it has none), `.set(v)` writes it alone; answers and forms carry the tenant in play's value only; criteria filter, order and page by it (memory, SQLite, Postgres, DuckDB); never grouped — `docs/core/by-tenant.md` | value type | `from sincpro_framework.ddd import ByTenant` |
| `archive_columns` / `audit_columns` | The columns `ArchivableMixin` / `AuditedMixin` need | function | `from sincpro_framework.data_layer.orm import template_table` → `template_table.archive_columns` / `template_table.audit_columns` |
| `map_aggregates` | Imperative mapping class → table; switches on the version check; infers relations from FKs; idempotent | function | `from sincpro_framework.data_layer.orm import map_aggregates` |
| `TableRelation` | Declares what the tables cannot say: `many_to_many`, `id_list`, `foreign_key`, `bus`, `resolved_by` | registry (declared into `map_aggregates(relations=…)`) | `from sincpro_framework.data_layer.orm import TableRelation` |
| `Relation` | Same declaration without the database kinds (`bus`, `resolved_by` only) | registry | `from sincpro_framework.ddd import Relation` |
| unit of work | `with repository.context() as unit:` — one session, one transaction, lazy relations | method (orm) | — |
| `Writes.SAVED` / `Writes.CHANGED` | Default explicit saves / opt-in session-tracked writes at commit | enum | `sincpro_framework.data_layer.orm` |
| `INumbering` / `MemoryNumbering` | `next_number(series, scope="")`, `take(series, count=1, scope="") -> range` | port / test double | `from sincpro_framework.ddd import INumbering`; `from sincpro_framework.data_layer.repositories import MemoryNumbering` |
| `DatabaseNumbering` / `numbering_table` | Number allocation participating in the database unit of work | adapter / table factory | `from sincpro_framework.data_layer.orm.sqlalchemy.adapters.numbering import DatabaseNumbering`; `from sincpro_framework.data_layer.orm import template_table` → `template_table.numbering_table` |
| `DatabaseIdempotencyRecords` / `idempotency_table` | A write run exactly once: the claim commits on its own, the answer in the write's unit of work — `@billing.idempotency.exactly_once(records)` (`sincpro-framework-caching`) | adapter / table factory | `from sincpro_framework.data_layer.orm import DatabaseIdempotencyRecords, template_table` → `template_table.idempotency_table` |
| `Hooks` | A bounded context's collection of hooks, handed to a repository | registry | `from sincpro_framework.ddd import Hooks` |
| `Hook` | One rule class; its methods are moments (`before_save`, `after_create`…) | base class | `from sincpro_framework.ddd import Hook` |
| `ArchivableMixin` | `archived_at`; `archive()` puts away instead of deleting — out of lists, found by id | dataclass mixin | `from sincpro_framework.ddd import ArchivableMixin` |
| `Archived` | `Criteria(archived=…)`: `EXCLUDED` (default, live only), `ONLY`, `INCLUDED` — what a list brings of an archivable entity | StrEnum | `from sincpro_framework.ddd import Archived` |
| `AuditedMixin` | `created_by` on insert, `updated_by` on each later update (it stays `None` until the first update), from `Database(actor=…)` | dataclass mixin | `from sincpro_framework.ddd import AuditedMixin` |
| `ChangeTrackingMixin` | One `EntityUpdated` per save of a stored aggregate, with every changed field; an insert records nothing — record your own created event | dataclass mixin | `from sincpro_framework.ddd import ChangeTrackingMixin` |
| `StaleAggregate` / `DuplicateAggregate` | A write lost a race: newer version / unique value taken | exception | `from sincpro_framework.ddd import exceptions` → `exceptions.StaleAggregate`, `exceptions.DuplicateAggregate` |
| `ProgrammingError` / `RelationNotResolved` | API used against its contract / relation read that nobody asked for | exception | `from sincpro_framework import exceptions` → `exceptions.ProgrammingError`; `from sincpro_framework.ddd import exceptions` → `exceptions.RelationNotResolved` |
| `DEFAULT_GET_ID` / `DEFAULT_READING` / `DEFAULT_ORDER` / `DEFAULT_DISPLAY` / `DEFAULT_LITERAL_SEARCH` | How the entity is read: the key `Get` finds it by, what one record brings (`Specification`), the list order (`Sort`s), the field shown beside the identity, the template a typed text fills (`Criteria` with `TEXT`). `@classmethod`s `Entity` defines with defaults; override what you need; what a caller's criteria names wins | `@classmethod` on the entity | `Entity`; `TEXT` from `sincpro_framework.ddd` |
| `Presentation` | Class attribute of an entity: form hints only (`readonly`, `required`, `readonly_when`, `required_when`, `visible_when`), fields named by lambda (`lambda a: a.code`) | declaration | `from sincpro_framework.ddd import Presentation` |
| words of a field / of a category | A field's label and help: `field(metadata={"label": MultiLanguage("Title", es="Título"), "help": ...})` (a plain `{"default": ...}` mapping is read as one too). A plain `StrEnum` names itself with `translations()` and each value with `choice_translations()` (`{cls.LOW: MultiLanguage("Low", es="Baja")}`): a field of that enum that declares no `label` takes the enum's, and `Meta.fields[x].choice_labels` carries the values' — written once in the enum, never per entity | `@classmethod`s on the enum (not members) | `MultiLanguage` from `sincpro_framework.ddd` |
| `computed(sql=…, python=…, default=…)` | A field that is an expression over the row, not a column: `balance: Decimal = computed(sql=lambda t: t.total - t.paid, python=lambda self: self.total - self.paid, default=Decimal("0"))`. `map_aggregates` maps the `sql` as a `column_property`; it is filtered, ordered and grouped like a column and never written. `python` is what a memory store answers (without it the store refuses to filter or group by the field). Prove the two agree with `ComputedFieldsContract` | dataclass field | `from sincpro_framework.ddd import computed`; contract in `sincpro_framework.test_environment.unit` |
| `When` | A hint's condition written as Python over the entity (`When(i.state != State.DRAFT, i.partner_id)`), read from the lambda's syntax tree and published as a criteria expression; `Condition.on`/`All`/`Any`/`Not` build the same where code assembles it | hint | `sincpro_framework.ddd` |
| `Get` / `GetMany` / `LiteralSearch` / `Search` / `DomainEvents` | Generic DTO bases naming entity and response: `class QueryGetInvoice(Get[Invoice, ResponseInvoice])`; `DomainEvents` answers the record's events from the event class its response holds | DTO bases | `sincpro_framework.ddd` |
| `history_of(*records)` | The criteria that reads several records' events together, each by its type and identity | function | `sincpro_framework.ddd` |
| `EntityReads[T]` | The Feature that answers those four DTOs from the entity's `DEFAULT_*`; the caller's criteria wins part by part (`Criteria.replaced_by`); extend by overriding `get`/`get_many`/`literal_search`/`search` | Feature base | `from sincpro_framework.ddd import EntityReads` |
| `ResponseRecord` / `ResponseRecords` | One record / a list by key (with `missing`), cut by the specification on the wire | response bases | `sincpro_framework.ddd` |
| `AggregateNotFound` | `Get` named a key with no record; `not_found` on every wire (404 REST) | exception | `from sincpro_framework.ddd import exceptions` → `exceptions.AggregateNotFound` |
| `@compute` | Method decorator: the field the method computes and what it reads, run in dependency order by `recompute` and by `save` (children first); `editable=True` proposes only when a change reaches it — a change of `customer_id` reaches what reads `customer` —, never on save; `upsert` computes what its row decides, `update_all` refuses a field a rule reads — recipe [rules.md](references/rules.md) | decorator | `sincpro_framework.ddd` |
| `@check` | Method decorator: a rule over the entity's own fields (raises `InvalidValue`); warns a form (`FormWarning`) for what a change reaches, refuses a save with `ChecksFailed` (all failures, lines first); `ContextKey.SKIP_CHECKS` for imports — recipe [rules.md](references/rules.md) | decorator | `sincpro_framework.ddd` |
| `apply_values` / `recompute` | Put a form's values on a record (read as each field's type) / run the computations a change reaches | functions | `sincpro_framework.ddd` |
| `Edit` / `EditAction` / `ResponseEdit` / `EntityEdits[T]` | A form's whole life in one command: `SAVE_DRAFT` the caller's draft (version + preview), `SAVE` it to the store, `DISCARD` it; `Get(draft=True)` / `Search(drafts=True)` find it again; the record sent back whole, its `id`/`version`/stamps left out (`assignable`); a project's command overrides `change` | DTO bases / StrEnum / Feature base | `sincpro_framework.ddd` |
| `Delete[T]` | A record removed by its key, answering nothing (204, `null`); `dry_run=True` answers a `Preview`; `origin_version` refuses a stale one; a `ChangeTrackingMixin` entity keeps `EntityDeleted` in its history; `EntityEdits.deleting` refuses by the domain and waits for the commit | DTO base (`DryRunnable`) | `sincpro_framework.ddd` |
| `Archive[T]` / `Restore[T]` / `Purge[T]` | A trash for an `ArchivableMixin` entity: put away (out of every list, still found by id), brought back, and the long archived deleted for good by `Purge(older_than=…)` — run by a cron of the project, never by the framework; hooks `archiving` / `restoring` / `deleting`; facts `EntityArchived` / `EntityRestored` / `EntityDeleted` | DTO bases (`DryRunnable`) | `sincpro_framework.ddd` |
| `Import` / `ImportFormat` / `ImportMode` / `ResponseImport` / `EntityImports[T]` | Records of one entity from CSV, JSON, JSON Lines or an Excel sheet, saved as a save saves them: references by natural key, `@key` or `id`, children from the rows below, one unit of work, `skip_invalid`, `dry_run`; `Export` with `ExportFormat.CSV`/`EXCEL` writes the file it reads back — recipe [importing.md](references/importing.md) | DTO base / StrEnums / response / Feature base | `sincpro_framework.ddd` |
| `ExternalKey` / `external_key_table` | The name another system gives a record (`origin`, `entity_type`, `entity_id`, `key`), one table per bounded context, saved with the record | entity / table factory | `sincpro_framework.ddd` / `sincpro_framework.data_layer.orm.sqlalchemy.entrypoint.template_table` |
| `ImportRefused` | A file an import does not take: every invalid cell in the problem's `errors` (422) | exception | `from sincpro_framework.ddd import exceptions` → `exceptions.ImportRefused` |
| `Message` / `MessageEvent` / `MessageChange` / `MessageAction` | Opt-in module `sincpro_framework.plugins.conversations` (the core never imports it): a message on a record is an entity with its own events, in its own tables — `message_table` + `message_event_table` from `sincpro_framework.plugins.conversations.adapters.tables`, one pair for the deployment: each context's class (`SalesMessage(Message)` with `event_class = SalesMessageEvent`) mapped on the same table as `Message` (`map_aggregates(registry, {Message: t, SalesMessage: t})`), each row storing its class (`extension_type`) so each context reads only its own; `post`, `edit`, `delete`, `restore`, `redact`, `pin`, `react`, `delivered` — recipe [conversations.md](references/conversations.md) | dataclass entity / event / StrEnum | `sincpro_framework.plugins.conversations` |
| `PostMessage` / `EditMessage` / `ChangeMessage` / `ReactToMessage` / `Timeline` / `MessageRevisions` / `FollowConversation` / `MarkConversationRead` / `EntityConversation[T]` | The conversation as use cases: posting never writes the record; every write answers `MessageAnswer` (message + `viewer_can`); a timeline of messages + the record's events newest first in four reads a page (the record within reach — a tenant's or a record rule's filter answers not found, reading or writing —, its messages, its events, one grouped count of replies); threads one level deep (`PostMessage(thread_id=root)`, `Timeline(thread_id=root)` answers `root` and its replies, each main-timeline entry its `replies`; a reply tells the thread's participants) (`after=` for what is new; its `topic`, told by the conversation itself once a write committed, heard on `GET /changes`); served with `@rest.resource("/orders")` under its record (`GET`/`POST /orders/{id}/messages`, …); one `may(action, message, dto)` (author-only edit/delete/redact by default), `actor_display`, `message_fields`, `attachments_of`, `discard_attachments`; refusals `MessageRefused`/`MessageNotFound`. Event-driven: `ConversationEvents` (the one subscriber of the message events: followers by authoring and mentions, one `Notification` per recipient and event by each follower's `NotificationLevel` (`ALL`/`MENTIONS`/`NOTHING`), one `Delivery` row per notification and channel sent through `Channel.send(outbound) -> Receipt` once committed, and with `summary_class` a `ConversationSummary` per record — `awaiting_reply` by `answers`, a late or repeated event counted right), `ChannelDeliveries` (`RecordDelivery` — a provider's receipt, forward only —, `ResendDeliveries` — what stayed queued or failed); inbound: `ReceiveMessage[T, R]` (a webhook's message, once per `(channel, external_id)` — unique in the table —, posted by its `author`; `may(MessageAction.RECEIVE…)` is False until the project grants it to its webhook's identity); deliveries are claimed before they are sent, receipts name them by `key` (our delivery id) or provider id and 404 when none, `ResendDeliveries(max_attempts=5)`; more reactions are Features on the message event in other bounded contexts, all handed by one `Subscriber(sales, bots, …)`, `NotificationInbox` (`Inbox`, `MarkNotificationsRead`), `ConversationListing` (`ConversationList`: exactly what the caller follows, each `unread`, `notified` — the badge — and `level`, `awaiting_only`; `MarkConversationRead` clears the badge), `FollowConversation(following=False)` unfollows, `EventPayload.REFERENCE` keeps content out of events; tables `subscription_table`/`notification_table`/`delivery_table`/`read_marker_table`/`summary_table`; tenants: the context's classes with `TenantOwnedMixin` + `tenant_columns()` + `tenancy.discriminator`. Chats with no record (`Chat`, `ChatKind` DIRECT/GROUP/CHANNEL, `chat_table`): `ChatDirectory[Chat]` answers `OpenChat`/`OpenDirectChat` (one per two people)/`ChangeChatMembers`/`EditChat`/`ChatList` (`GET /chats/mine`: activity order, `unread`, `notified`, `level`) and the entity's `Get`/`Search` within what the caller sees (their chats + channels: what a generated client entity needs), `ChatConversation[Chat]` is a record's conversation read and written by members (a private chat is not found for others; `may(ChatAction…)`/`may(MessageAction…)` overridable); members are subscriptions `MEMBER` at the kind's level; both under `@rest.resource("/chats")` | DTO bases / Feature bases | `sincpro_framework.plugins.conversations` |
| `MessageContent` / `BodyFormat` / blocks | What any message says: `body` + `format` (TEXT/MARKDOWN/HTML), `files` (`StoredFile`), `blocks` (cards discriminated by `kind`: record, actions, fields, approval, audio, video, event, link, template, custom), `mentions` (`EntityRef`); `checked()`, `plain()` | dataclass / StrEnum / DTOs | `sincpro_framework.plugins.conversations.messages` |
| `PreviewEntity` / `ResponsePreviewEntity` / `FieldState` | DTO base answered by `EntityReads.preview`: values that moved, field states, warnings — nothing stored | DTO bases | `sincpro_framework.ddd` |
| `refuse_stale` | Activating a draft (stored by the context: `self.context.drafts()`, skill `sincpro-framework-context`): `StaleAggregate` when the record changed since the draft started | function | `from sincpro_framework.ddd import refuse_stale` |
| `read_only` / `warn_form` / `FormWarning` | The block where every store write, numbering `take` and SQL session flush raises; warnings collected inside it | context manager / function / exception | `sincpro_framework.ddd` |

"Aggregate" is the DDD root; a sum or a count is a **measure** (`sincpro-framework-criteria`).
A `Hook` is your rule for one aggregate; a repository mixin (`ChangeTrackingRepositoryMixin`) is
framework behaviour of the store — you write hooks, not repository subclasses.

## Architecture

**(a) Inside the framework.** `sincpro_framework/ddd/` holds the ports and vocabulary
(`Entity`, mixins, `Criteria`, `IRepository`, capability ports, `Hooks`, `MemoryRepository` as the
stdlib default). `sincpro_framework/data_layer/orm/sqlalchemy/` is the only place SQLAlchemy is imported
(`Database`, the SQL `Repository`, `data_mapper.py`, `relation_resolver.py`); importing
`sincpro_framework.data_layer.orm` without the `[sqlalchemy]` extra raises an `ImportError` naming the extra.

**(b) Inside a consumer service** — each bounded context is one `BoundedContext`:

```text
domains/billing/
  __init__.py                 billing = config_billing_framework("billing"); then `from . import services`
  domain/invoice.py           @dataclass Invoice(Entity) · Invoices(EntityCollection[Invoice]) — no DB import
  infrastructure/
    tables.py                 registry() · template_table.entity_table(...) · def apply_mappings(): map_aggregates(...)
    hooks.py                  billing_hooks = Hooks("<pkg>.billing.services.hooks")   # names the package it walks
    dependencies.py           DependencyContextType (repository: Repository) · register_dependencies():
                                from .hooks import billing_hooks
                                billing_hooks.inject(billing); add_dependency("repository", Repository(database, billing_hooks))
    framework.py              typed Feature/ApplicationService/Hook bases · config_billing_framework():
                                BoundedContext(...), apply_mappings(), register_dependencies()
  services/
    register_invoice.py       Command* · Response* · @billing.feature(...) class RegisterInvoice(Feature)
    hooks/__init__.py         (empty)
    hooks/total_is_positive.py  from <pkg>.billing.infrastructure.hooks import billing_hooks
                                @billing_hooks.on(Invoice) class TotalIsPositive(Hook)
```

The bus is built in `infrastructure/framework.py` and created in the context's `__init__.py`
**before** `services/` is imported, because the decorators register against that instance.
Schema changes are migrations (`sincpro-framework-operations`); `metadata.create_all` is for tests.

**(c) One call — a Feature saving an aggregate:**

```text
billing(CommandPostInvoice) → PostInvoice.execute
  with self.repository.context() as unit:      one session, one transaction
    invoice = unit.get(Invoice, id)             row → dataclass (after_read hooks)
    invoice.post()                              pure domain rule, may invoice.record(event)
    unit.save(invoice)                          before_save/before_update hooks
                                                → flush: UPDATE … WHERE version = :loaded
                                                  0 rows → StaleAggregate · unique clash → DuplicateAggregate
                                                → after_save/after_update hooks (NOT committed yet)
  block exits                                   COMMIT  (an exception inside → ROLLBACK)
  publish invoice.pull_events()                 only after the commit
```

## Mistakes an agent makes

Silent ones first — the runtime gives no error for these.

- **A dataclass field with no `Column` is never stored.** It saves without error and comes back
  with its default. Every persisted field needs a column in `template_table.entity_table(...)`.
- **A mixin without its columns does nothing.** `ArchivableMixin` without `*archive_columns()`:
  `archive()` stamps nothing durable and archived rows still appear (only a `Dropped("archived_at")`
  hints at it). `AuditedMixin` needs `*audit_columns()` **and** `Database(url, actor=lambda: …)`,
  otherwise `created_by`/`updated_by` stay `None`.
- **Changing an aggregate without `save`.** It is never written: outside `context()` the change
  is lost, inside it the change is put back at the end of the block and a warning names the class
  ("Account changed inside context() and was never saved"). So is what changed after the last
  `save`, and a line added to a relation or taken out of it. A save writes the root and its parts,
  never another aggregate it points at: `invoice.customer` has its own `save`. `MemoryRepository`
  does the same inside its `context()`; outside one it hands back the very object it holds, so a
  change there passes a test unsaved. Always `save`;
  `context(writes=Writes.CHANGED)` exists for a block that wants the session to write what it
  tracked.
- **A `dict`/`list` column for a value with a shape.** `Column("address", JsonText)` reads back a
  `dict`, and `invoice.address.city` fails far from the table. Type the field as the model and the
  column `TypedJson(Address)`. A change made inside the value (`invoice.address.city = "Sucre"`,
  `lines.append(...)`) is written by the save like an assignment — the `Database` compares a copy
  taken when read — so no `flag_modified` and no reassigning to "make it dirty".
- **Removing a child by mutating the collection.** A root saves its children by itself, but only
  an **assignment inside `context()`** removes: `workspace.repositories = [retained, added]` settles
  what the relation read and no longer holds. Reading and saving never deletes; outside
  `context()` an assignment cannot know what it replaced and removes nothing. `remove(root)`
  settles its children as the relation declares — `orphans=Orphans.DELETE` or
  `Orphans.DETACH`; with nothing declared it is refused while there are children. `owned=False`
  declares a reference to another aggregate (better held by id). Hand-written "remove the
  previous children, set their FK, save them" loops are not needed —
  `references/repository-and-writes.md`.
- **Several `save` calls outside `context()` are separate transactions.** A failure in the second
  leaves the first committed. Writes that must succeed together go in one `with repository.context()`.
- **`after_save` is not "after commit".** Inside `context()` the block can still roll back; sending
  an email or publishing from a hook announces a fact that may never happen. Publish
  `pull_events()` after the block (or give the repository `publish_on_commit=`,
  `sincpro-framework-domain-events`).
- **`infrastructure/` importing from `services/`.** The hook collection lives in
  `infrastructure/hooks.py`, never in `services/hooks/__init__.py`: `services/__init__.py` imports
  the use cases, they import the bus still being built, and boot fails with a circular
  `ImportError`.
- **Hooks that never run.** `Hooks()` imports the package whose `__init__.py` created it; built
  in an ordinary module it imports only that module, so hooks elsewhere never register. A
  collection not passed to the repository (`Repository(database, billing_hooks)`,
  `MemoryRepository(hooks=billing_hooks)`) runs nothing.
  `assert list(billing_hooks)` in a test proves the wiring.
- **State on `self` in a hook or Feature** is shared by every request on every thread — one
  instance serves them all. Hold request data in locals.
- **A plain `Table(...)` instead of `entity_table`** without a `version` column maps without the
  stale-write check: concurrent writers overwrite each other quietly.
- **`retrying(work)` with a `work` that does not re-read** fails the same way every attempt. The
  callable opens `context()`, reads, decides and saves.
- **A read record that cannot be printed or compared.** Outside `context()`, `repr()`, `==`,
  `f"{record}"` and `asdict()` read every field, relations included, and an unread relation raises
  `RelationNotResolved`. Declare relation fields `field(default=None, repr=False, compare=False)` /
  `field(default_factory=list, repr=False, compare=False)`; never `asdict` an aggregate — build the
  Response field by field.
- **Redeclaring a reserved field.** `id`, `created_at`, `updated_at` and `version` (and a mixin's
  own fields: `archived_at`, `created_by`, `updated_by`) belong to `Entity`; a subclass that
  redeclares one is refused when the class is defined — `version` is the optimistic lock.
- Loud, but common: reading a relation outside `context()` that the `specification` did not name
  raises `RelationNotResolved`; `for_update=True` outside `context()` raises `ProgrammingError`.

## The shape

```python
# domains/billing/domain/customer.py  — one aggregate per file
from dataclasses import dataclass, field
from sincpro_framework.ddd import Entity

@dataclass
class Customer(Entity):
    name: str = ""
    invoices: list["Invoice"] = field(default_factory=list, repr=False, compare=False)  # one2many

from .invoice import Invoice  # noqa: E402 — at the bottom, never under TYPE_CHECKING

# domains/billing/domain/invoice.py
from dataclasses import dataclass, field
from sincpro_framework.ddd import Entity, EntityCollection
from .customer import Customer

@dataclass
class Invoice(Entity):
    number: str = ""
    customer_id: str = ""
    total: int = 0
    state: str = "draft"
    customer: Customer | None = field(default=None, repr=False, compare=False)  # many2one, same FK

    def post(self) -> None:                       # the rule lives on the aggregate it changes
        if self.total <= 0:
            raise ValueError("an empty invoice cannot be posted")
        self.state = "posted"

class Invoices(EntityCollection[Invoice]): ...

# domains/billing/infrastructure/tables.py
from sqlalchemy import Column, ForeignKey, Integer, Text
from sqlalchemy.orm import registry
from sincpro_framework.data_layer.orm import map_aggregates, template_table

billing_registry = registry()
customer_table = template_table.entity_table("customer", billing_registry.metadata, Column("name", Text, nullable=False))
invoice_table = template_table.entity_table(
    "invoice", billing_registry.metadata,
    Column("number", Text, nullable=False, unique=True),
    Column("customer_id", Text, ForeignKey("customer.id"), nullable=False),
    Column("total", Integer, nullable=False),     # NOT NULL: a page can order by it
    Column("state", Text, nullable=False),
)

def apply_mappings() -> None:                     # called by config_billing_framework
    map_aggregates(billing_registry, {Customer: customer_table, Invoice: invoice_table})

# domains/billing/services/register_customer.py
@billing.feature(CommandRegisterCustomer)
class RegisterCustomer(Feature):                  # the context's typed base: self.repository
    def execute(self, dto: CommandRegisterCustomer) -> ResponseRegisterCustomer:
        customer = Customer(name=dto.name)
        self.repository.save(customer)
        return ResponseRegisterCustomer(customer_id=customer.id)
```

Type `repository:` on `DependencyContextType` with `sincpro_framework.data_layer.orm.Repository` when
Features use `context()`, `narrowed()` or `retrying()`; with `ddd.IRepository` when they only
use the common surface (then `MemoryRepository` substitutes in tests).

## The rules that matter

- **An aggregate is a plain `@dataclass` inheriting `Entity`** (mixins first:
  `class Customer(ArchivableMixin, Entity)`). It imports nothing from the database. `id` is a
  UUID v7, so ordering by `id` is ordering by creation.
- **One table per aggregate, declared once in infrastructure** with `entity_table`.
  `map_aggregates` infers relations from foreign keys; declare only what the tables cannot say.
- **Writes are explicit, reads are generic.** `save` one or many — the root with the children
  it owns — `remove`, `archive`. A hand-built aggregate with an existing id is a duplicate, not
  an update: read it, change it, save it. `upsert` and `update_all`/`remove_all` exist for the
  writes with no rule to enforce, and skip the hooks.
- **The transaction is configured where it begins**: `context(isolation=Isolation.SERIALIZABLE)`,
  `read_only=True`, `timeout=`; publish in `unit.after_commit(...)`, never in a hook.
- **A stale write is refused** (`StaleAggregate`); read again and decide again.
- **`repository.context()` is one unit of work** shared by repositories using the same
  `Database` instance, including child Features. Two Database objects or two stores are not
  one transaction. `separate=True` deliberately opens another transaction.
- **A relation is resolved once per page, and refused if you did not ask for it.** No hidden N+1.
- **`get(id)` is the stored aggregate**: every scalar, no relation, never a page.
  `get(id, detail=detail_of(Model))` is still that one aggregate, with the relations the
  entity's `DEFAULT_READING` names resolved onto it on SQL; `MemoryRepository` already
  holds them.
- **Reads of one aggregate are `EntityReads`, not hand-copied Features.** Name the DTOs
  (`Get`, `GetMany`, `LiteralSearch`, `Search` with `[Entity, Response]`), register them on one
  `EntityReads[Entity]`, override a read and call `super()` to extend it. What they bring by
  default is the entity's own `DEFAULT_*` class methods — never a `default_factory` on each
  DTO — and a caller's criteria wins for every part it names. Writes stay Commands with an
  intent, written by hand. Recipe: [references/entity-reads.md](references/entity-reads.md).
- **A value a form must see before saving is a computation, not a hook.** Declare
  `@compute` on the entity's method; `save` and `EntityReads.preview` run the same `recompute`, and
  nothing is written inside a preview (`ProgrammingError`). Recipe:
  [references/preview.md](references/preview.md). What a form holds between requests is a draft
  stored by the context (`self.context.drafts()`), never a half-saved record — skill
  `sincpro-framework-context`, recipe `references/drafts.md`.
- **Form hints are defaults for a client, never rules.** `presentation`'s `readonly`,
  `required`, `*_when` and the dataclass defaults reach `Meta.fields`; nothing checks them on
  save. A rule the server enforces over the entity's own fields is a `@check` on the entity
  ([references/rules.md](references/rules.md)); one that reads outside the record is a
  `before_save` hook. Recipe: [references/form-hints.md](references/form-hints.md).
- **The aggregate records events; save stores mapped facts with it.** Publishing is separate:
  the Feature publishes after the commit, or the repository does with `publish_on_commit=` and
  stamps the stored row with how its delivery went.

## Numbering and aggregate views

Use `AggregateRepository[Invoice](repository, Invoice)` when callers should omit the model
argument, or `DatabaseAggregateRepository[Invoice]` when they also need SQL operations.
These wrap the existing store; they are not independent connections or transactions.

`DatabaseNumbering(database, numbering_table(...))` allocates by series and optional scope.
Allocate the number **inside the same database unit of work that saves the document** so a
rollback also returns the allocation. Calling outside commits the allocation independently;
`MemoryNumbering` cannot prove concurrency or rollback. Do not use `MAX(number) + 1`.

## References

- [references/aggregate.md](references/aggregate.md) — `Entity`, mixins, collections, value objects, extension
- [references/repository-and-writes.md](references/repository-and-writes.md) — tables, `save`/`remove`/`archive`, unit of work, reads, testing
- [references/relations.md](references/relations.md) — the kinds, inference, cost
- [references/hooks-and-mixins.md](references/hooks-and-mixins.md) — `Hook`/`Hooks`, moments, wiring, ordering
- [references/entity-reads.md](references/entity-reads.md) — `DEFAULT_*` + `EntityReads`: get, get many, select by text, list
- [references/edits.md](references/edits.md) — `Edit` + `EntityEdits`: save a form's draft, save the record, discard the draft; find it after the client lost its state; a project's own command; `Delete` with its dry run and `deleting`; a trash (`Archive`/`Restore`/`Purge`) and which one when; a field a form must not write
- [references/importing.md](references/importing.md) — `Import` + `EntityImports`: records of one entity from CSV, JSON or Excel, with references by key, external keys (`@key`), children, one unit of work, a dry run; the export that writes the same file back
- [references/conversations.md](references/conversations.md) — `Message` + `EntityConversation`: messages, notes, replies, files and cards on a record as an entity with its own events and tables; the timeline and its cost; what a project overrides; followers, notifications, inbox and channels
- [references/preview.md](references/preview.md) — computed fields, `apply_values`, `PreviewEntity`: what a record becomes before it is saved
- [references/rules.md](references/rules.md) — `@check` and `@compute` on the entity: where each rule goes, when it runs (save refuses, form warns), editable proposals, lines, skipping for imports
- [references/form-hints.md](references/form-hints.md) — form hints in `presentation`, what a client receives, enforcing one with a hook
- [references/document-form.md](references/document-form.md) — a document with lines served to a form: what the entity declares, which built-in use case answers each question (defaults, onchange, draft, save, post), how the lines travel, where errors and warnings point

## Related

- Queries, listings, counts, measures: `sincpro-framework-criteria`
- Domain events, change tracking, event sourcing, publishing: `sincpro-framework-domain-events`
- Migrations of these tables: `sincpro-framework-operations`
- A module in another repository adding fields to one of these entities: `sincpro-framework-extensions`
- Bus, Features, `DependencyContextType`: `sincpro-framework` (router) and `sincpro-framework-core`
