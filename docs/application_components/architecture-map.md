# Architecture map

`architecture_of` reads a composition and answers how it is built, as one JSON document: each
bounded context's use cases and of which kind, its aggregates with their Active Record binding,
hooks and rules, the events they record and who handles them, its dependencies, how the contexts
meet, how many patterns answer each design question, and what will hurt. It is the page a design
review, a CI artifact or an agent reads before judging a service.

`architecture_view` reads the same map by priority — domain first, then the use cases grouped
under the entity they serve, events, integrations, access, surface and health — for the whole
composition or one context, as JSON for an agent and Markdown for a person
(`architecture_markdown`). Whoever wants everything reads the map; whoever wants to understand
the design first reads the view.

## The problem

A service has six contexts and 140 use cases. A reviewer asks simple questions: which contexts
call which? Is a write in an interaction or in a Feature? Which aggregates read themselves through
Active Record, and which use cases read another context's model? Is `InvoiceIssued` delivered,
and who handles it? How many ways do the use cases read an aggregate?

Every answer is in the code, spread over registrations, dependency files, decorators and method
bodies. Two reviewers counting by hand disagree, a third one counts again after a release, and
nobody notices that a deliverable event lost its publisher or that two contexts now call each
other in a cycle. The contract (`metamodel_of`) says what a client calls; the service map says
where each operation runs; neither says how the contexts are built.

## The engineering concepts

- **Architecture fitness functions.** A fitness function is an objective, repeatable check of an
  architectural characteristic, run as part of the build
  ([Building Evolutionary Architectures](https://evolutionaryarchitecture.com/)).
- **Context map.** The bounded contexts of a system and the relationships between them, the
  picture Domain-Driven Design draws to keep integration explicit
  ([Bounded Context](https://martinfowler.com/bliki/BoundedContext.html)).
- **Effective number of types.** How many categories a population really holds, weighed by their
  shares: the Hill number of order 1, `exp(H)` with `H` the Shannon entropy
  ([Hill, 1973](https://doi.org/10.2307/1934352)). Two patterns used half and half count 2; one
  used nine times in ten and another once count 1.38.

## How the industry solves it, and the alternatives

| Approach | Where it appears | Trade-off |
|---|---|---|
| Architecture rules as tests | [ArchUnit](https://www.archunit.org/), [jQAssistant](https://jqassistant.org/) | Rules over the code's dependency graph, checked in the build. They see packages and calls, not what a framework registered: a use case, a rule or a binding is a class like any other. |
| Module verification and documentation | [Spring Modulith](https://docs.spring.io/spring-modulith/reference/verification.html) `ApplicationModules.verify()` and its [Documenter](https://docs.spring.io/spring-modulith/reference/documentation.html) | Reads the application's modules, their dependencies and published events, and writes diagrams. Tied to Spring's module model. |
| Architecture as a diagram model | [C4 model](https://c4model.com/) with Structurizr | A model kept beside the code and rendered as diagrams. Written by hand, so it drifts from the code. |

## How Sincpro does it, and why

- **Read off the registries the runtime keeps.** A bus knows its handlers and its dependencies;
  a model knows the repository it is bound to; a repository knows its hooks and whether it
  publishes on commit; `AccessControl.of(bus)` and `Tenancy.of(bus)` know what guards a bus. The
  map reads these, so what it says is what runs, not what a diagram claims.
- **The source only for what no registry knows.** Which dependencies a handler names
  (`self.payments`), which models it reads (`Invoice.get`), how often it runs as the system, and
  which events an aggregate records (`record(InvoiceIssued(...))`) are read from the handler's and
  the aggregate's own source, parsed and never run.
- **Deterministic.** Everything is ordered by name; the version is the fingerprint of the
  content. The same code writes the same bytes, so a CI step stores the map with the release and
  a reviewer diffs two releases line by line.
- **Patterns as a number.** Each design question — how a use case reads, how an interaction
  writes, how a context reaches another — lists the mechanisms the composition uses and their
  effective number. A question that should have one answer and scores 1.8 is where to converge.
- **Problems in one sentence each.** The guards' and components' own checks
  (`AccessControl.verify`, `Tenancy.find_problems`, the interactions' startup check) and what only
  the whole map shows: a cycle between contexts, a deliverable event no repository publishes, a
  use case reading another context's model through Active Record. An interaction that writes
  itself is told as a fact (`writes itself`), not a problem: the interaction is the backend's
  live context and may write like any use case.
- **Two reads of one map.** The map keeps every fact flat and whole — each Command's shape, each
  route, each generated operation. The view regroups the same facts around the domain: each
  entity with its fields and the docstring under each, its rules and the events it records;
  under it, the use cases that serve it — an interaction as one entry with its operations, each
  with its own gate, reads, writes and `path:line` —;
  then events, integrations, access, surface and health. It reads the map alone, so it is as
  deterministic as the map. Asked the same twelve questions about one context, an agent reading
  the view answered as well as one reading the map, with a sixth of the text and far less
  searching.
- **An interaction is read per operation.** Each operation's facts are those of its method and of
  the helpers it calls (`self._invoice(…)`), so opening a screen that only reads is not told as
  writing because another operation of the class writes. A framework handler of an entity
  (`EntityReads`, `EntityEdits`, `EntityConversation`) is read the same way: the path its
  `execute` routes each Command to, and the project's overrides that path reaches — posting a
  message runs `actor_display`, editing one does not.
- **Effects followed where they happen.** A use case emits what the entity methods it calls
  record (`payment.approve(…)` → `PaymentApproved`), at any depth and through the domain
  objects that build entities (`plan.installments()` → `Installment.issue(…)` →
  `InstallmentIssued`), and what an entity names for the framework to record (`change_event`,
  `event_class`). What a local holds is read off the annotations it reaches — a parameter's, a
  relation's (`payment.installments: EntityCollection[Installment]`), a helper's return, a
  tuple's position —, so `repository.save(installments)` writes Installment however
  `installments` was found. What the framework does with no line of the project — the read of a
  get or a list, the write of an edit, a conversation's message — is told too.
- **Nothing is changed by reading.** The map builds no bus — a build joins the process store —,
  opens no session and closes no hook collection, so it runs in a build with no database and a
  hook registered afterwards is not refused as late.

```mermaid
flowchart LR
    Buses["registry.all()"] --> Registries["handlers, dependencies,<br/>bound models, hooks, guards"]
    Buses --> Source["handler and aggregate source<br/>(parsed, never run)"]
    Registries --> Map["architecture_of"]
    Source --> Map
    Map --> Contexts["contexts: use cases, entities,<br/>events, dependencies"]
    Map --> Integrations["integrations: bus, active_record, event"]
    Map --> Patterns["patterns: mechanisms and exp(H)"]
    Map --> Problems["problems"]
```

## Executable example

Billing issues invoices and records `InvoiceIssued`, a deliverable event; Payments handles it.
Billing calls Payments' bus to read what an invoice was paid. The blocks run top to bottom as one
module.

```python
from dataclasses import dataclass

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.plugins.auth import AccessControl, Permission
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    ActiveRecordMixin,
    DeliverableEventMixin,
    DomainEvent,
    Entity,
)
from sincpro_framework.entrypoints import architecture_of, effective_patterns


class BillingPermission(Permission):
    ISSUE = "billing.invoice.issue"


@dataclass(kw_only=True)
class InvoiceIssued(DeliverableEventMixin, DomainEvent):
    name = "docs.billing.invoice.v1.issued"


class BillingModel(ActiveRecordMixin):
    pass


@dataclass
class Invoice(BillingModel, Entity):
    total: int = 0

    def issue(self) -> None:
        self.record(InvoiceIssued())


class CommandIssueInvoice(DataTransferObject):
    total: int


class ResponseIssueInvoice(DataTransferObject):
    id: str
    paid: int


class QueryPaid(DataTransferObject):
    invoice_id: str


class ResponsePaid(DataTransferObject):
    amount: int


billing = UseFramework("billing", log_after_execution=False)
payments = UseFramework("payments", log_after_execution=False)
repository = MemoryRepository()
billing.add_dependency("repository", repository)
billing.add_dependency("payments", payments)
billing.configure_active_record_model(BillingModel, repository)
auth = AccessControl[BillingPermission]()
auth.on(billing)


@billing.feature(CommandIssueInvoice)
@auth.requires(BillingPermission.ISSUE)
class IssueInvoice(Feature):
    def execute(self, dto: CommandIssueInvoice) -> ResponseIssueInvoice:
        invoice = Invoice(total=dto.total)
        invoice.issue()
        invoice.save()
        paid = self.payments(QueryPaid(invoice_id=invoice.id), ResponsePaid)
        return ResponseIssueInvoice(id=invoice.id, paid=paid.amount)


@payments.feature(QueryPaid)
class Paid(Feature):
    def execute(self, dto: QueryPaid) -> ResponsePaid:
        return ResponsePaid(amount=0)


@payments.feature(InvoiceIssued)
class OpenReceivable(Feature):
    def execute(self, dto: InvoiceIssued) -> None:
        return None
```

The map of both contexts says what each use case is and uses, what the aggregate records and who
handles it, and that the two contexts meet by bus and by event:

```python
architecture = architecture_of([billing, payments])
issue = architecture["contexts"]["billing"]["use_cases"]["billing.CommandIssueInvoice"]
assert issue["kind"] == "feature"
assert issue["access"] == "billing.invoice.issue"
assert issue["uses"] == ["payments"]
assert architecture["contexts"]["billing"]["entities"]["Invoice"]["active_record"] is True
issued = architecture["contexts"]["billing"]["events"]["docs.billing.invoice.v1.issued"]
assert (issued["deliverable"], issued["recorded_by"]) == (True, ["Invoice"])
assert [(one["context"], one["use_case"]) for one in issued["handled_by"]] == [
    ("payments", "docs.billing.invoice.v1.issued")
]
assert [(one["from"], one["to"], one["by"]) for one in architecture["integrations"]] == [
    ("billing", "payments", "bus"),
    ("billing", "payments", "event"),
]
```

The event is deliverable, but Billing's repository publishes nothing on commit: the map says so.
The same code maps to the same version, and the effective number of patterns is 1 when one
mechanism answers a question:

```python
assert (
    "docs.billing.invoice.v1.issued is deliverable but no repository of billing publishes on "
    "commit: nobody hands it on"
) in architecture["problems"]
assert architecture_of([payments, billing])["version"] == architecture["version"]
assert architecture["patterns"]["integrations"]["mechanisms"] == {"bus": 1, "event": 1}
assert architecture["patterns"]["integrations"]["effective"] == 2.0
assert effective_patterns({"repository": 9, "active_record": 1}) == 1.38
```

The view reads the map by priority. Billing's page starts with its domain — `Invoice`, its
fields, the event it records —, then the use cases under the entity they serve, and the same
view renders as a Markdown page:

```python
from sincpro_framework.entrypoints import architecture_markdown, architecture_view

view = architecture_view(architecture, "billing")
assert list(view)[3:] == [
    "overview",
    "domain",
    "use_cases",
    "events",
    "integrations",
    "access",
    "surface",
    "health",
]
invoice = view["domain"]["entities"][0]
assert (invoice["entity"], invoice["fields"], invoice["emits"]) == (
    "Invoice",
    {"total": "int"},
    ["issued"],
)
assert view["use_cases"]["Invoice"][0]["use_case"] == "CommandIssueInvoice"
assert view["use_cases"]["Invoice"][0]["calls"] == ["payments.QueryPaid"]
assert architecture_markdown(view).startswith("# billing")
assert [one["context"] for one in architecture_view(architecture)["contexts"]] == [
    "billing",
    "payments",
]
```

From the command line, the map of a composition root's buses or gateways, on stdout:

```bash
python -m sincpro_framework.entrypoints architecture shop.http:everything > architecture.json
```

The view, as JSON or as Markdown, or written as one page for the composition and one per
context — `index.md`, `index.json`, `billing.md`, `billing.json`… —, the map's version printed:

```bash
python -m sincpro_framework.entrypoints architecture shop.http:everything --view --format markdown
python -m sincpro_framework.entrypoints architecture shop.http:everything --view --out docs/architecture
```

For an agent, `--review` prints a review prompt — domain first, then use cases per entity,
events, integrations, access, surface and health — followed by the view of the composition and
of each context, so the review cites what runs rather than what it guesses from the source:

```bash
python -m sincpro_framework.entrypoints architecture --review shop.http:everything | claude -p
```

`--context billing` keeps the composition's page and that context's alone. `--full` follows the
prompt with the whole map instead — every shape, route and generated operation —, focused on the
context when one is named; without `--review`, `--context` prints the map focused on it.

```bash
python -m sincpro_framework.entrypoints architecture --review --context billing shop.http:everything
python -m sincpro_framework.entrypoints architecture --review --full shop.http:everything
```

## The view's words

The map keeps the framework's names (`records`, `record_rules`, `field_rules`, `deliverable`);
the view says the same facts in the words a design review uses, in its JSON keys and on its
pages alike:

| The map says | The view says | Meaning |
|---|---|---|
| `records` | `emits` | The domain events an entity or a use case may record — every branch counted |
| `models` / `writes_models` | `reads` / `writes`; on an entity, `written_by` | The entities a use case reads and saves; the use cases that save an entity |
| `record_rules` | `row_access` (`rule`, `granted_by`, `only_inside`, `declared_at`) | Which records a caller reads and writes |
| `field_rules` | `field_access` (`field`, `read`, `change`, `declared_at`) | Which fields a caller reads or changes |
| `hooks` | `lifecycle_hooks` | The repository hooks around its saves |
| `recorded_by` + `recorded_in` | `emitted_by` | Who emits an event |
| `deliverable` | `published` | The event leaves its context; otherwise it is a local log |
| `access_kind` | a permission: `open (anyone)`, `signed in`, or the permission named | Who may call a use case |
| `within` | `only_inside` / `row_access_only_inside` | Row access that exists inside those use cases alone — on a context's page, each such rule that names its use cases, with the entity and context it sits on, its permission and `declared_at` |
| `as_system` | `as_system` — "past row and field access" | Reads and writes every record, on purpose |
| generated operations | framework-generated | Operations the framework wrote: no code to review |
| `writes` without `delegates_to_feature` | `writes_itself` | The interaction operations that save through what they hold rather than calling a Feature |

Each page ends with these terms, one line each, so a reader new to the framework reads it
without this page.

## Reference

| Name | Where | What it does |
|---|---|---|
| `architecture_of(targets)` | `sincpro_framework.entrypoints` | The map of one bus, of several (`registry.all()`), or of the gateways serving them — which add each use case's `exposed` routes —, as a `dict` with `version`, `contexts`, `integrations`, `patterns`, `problems`, `summary` and `complexity`. Two buses with one name raise `ProgrammingError`. |
| `export_architecture(buses, path)` | `sincpro_framework.entrypoints` | Writes the map as indented JSON with sorted keys and a final newline; answers its version. |
| `effective_patterns(mechanisms)` | `sincpro_framework.entrypoints` | `exp(H)` of a `{mechanism: uses}` mapping, to two decimals; `0.0` for none. |
| `python -m sincpro_framework.entrypoints architecture module:targets` | command line | The map of the buses and gateways `targets` names, as JSON on stdout; the framework's logs go to stderr. |
| `composition_of(targets)` | `sincpro_framework.entrypoints` | The buses and gateways a bus, a gateway, a registry or any collection of them names: what `architecture_of` and the command line accept. |
| `focused(architecture, context)` | `sincpro_framework.entrypoints` | The map seen from one context: that context alone in `contexts`, the integrations and problems that concern it, `focus` naming it; `summary`, `patterns` and `complexity` kept whole. An unknown context raises `ProgrammingError`. |
| `architecture_review(targets, context=None, full=False)` / `architecture --review [--context NAME] [--full]` | `sincpro_framework.entrypoints` | A prompt for an agent to review the architecture by priority, domain first, followed by the view as Markdown — the composition and each context, or the composition and `context`. With `full`, the category prompt followed by the whole map as compact JSON, `focused` on `context` when given. |
| `architecture_view(architecture, context=None)` | `sincpro_framework.entrypoints` | The map read by priority: the composition (`level: composition` — a row per context, the integrations, use cases, events, access, data rules, surface, health) or one context (`level: context` — `overview`, `domain`, `use_cases`, `events`, `integrations`, `access` — gates by kind, the `open` use cases, what each gated one `requires`, `as_system`, `within` —, `surface`, `health`). An unknown context raises `ProgrammingError`. |
| `architecture_views(architecture, context=None)` | `sincpro_framework.entrypoints` | `{"composition": …, "contexts": {name: …}}` — every context, or `context` alone. |
| `architecture_markdown(view)` | `sincpro_framework.entrypoints` | A view as a Markdown page: tables, the integrations as a Mermaid graph, the same facts in the same order, and the terms it uses at the end. |
| `export_architecture_view(targets, directory, context=None)` / `architecture --view --out DIR [--context NAME]` | `sincpro_framework.entrypoints` | Writes `index.md`, `index.json` and `<context>.md`, `<context>.json` — every context, or `context` alone — into `directory`; answers the map's version. Every page name is checked before the first is written: a context whose name is not one path segment (`sales/retail`), is `index`, is a name Windows keeps for a device (`CON`, `NUL`, `COM1`…), or equals another but for case raises `ProgrammingError`. `architecture --view [--context NAME] [--format json\|markdown]` prints the views instead. |
| `IRepository.hooks` | `sincpro_framework.ddd.repositories` | The hook collection a repository runs, or `None`. |
| `IRepository.publishes_on_commit` | `sincpro_framework.ddd.repositories` | What a repository hands to a publisher on commit, or `None`. |
| `UseFramework.active_record_mixins` | `sincpro_framework` | The Active Record mixins a bus bound with `configure_active_record_model`, in order — whose models belong to its context, even on a repository another bus shares. |
| `response_of(handler, command)` | `sincpro_framework.introspection.inspector` | What a handler answers to a Command, read off its declarations without building the bus — `execute`, the DTO's type, else the method that takes the Command. |
| `Hooks.in_force()` | `sincpro_framework.ddd.repositories.hooks` | The hooks that run, in order — replaced and switched-off ones aside —: the package walked as a first use would, the collection left open. |

**A context** (`contexts[name]`):

| Key | Holds |
|---|---|
| `use_cases` | By Command identity: `kind` (`feature`, `app_service`, `interaction`, `record_operations`, `event_handler`), `handler`, `role`, `entities`, `uses` (the dependencies its source names), `reads` (`repository`, `active_record`), `models` (each `{context, entity}` read: a call to Active Record's own API or to a classmethod of the model that reads — one that only builds a record, or a staticmethod that only builds a criteria, is no read —, a relation of a record it holds, a helper of another class annotated to return the entity, or the framework's own read for a get, a list, a history, an export, a preview, an edit or a conversation), `writes` (calls to `save` / `remove` / `archive` on a repository it holds, or on an Active Record model or a record made from one — never on a list or its state) with `writes_models` (the models written, as far as the source and the annotations say: a record made from a model, saved directly or through a repository, alone, built inline or in a list — `repository.save([invoice, receipt])` —, a collection a relation or a helper answers, filtered or not; and what the framework writes for an edit, a delete, an archive, a restore, a purge, an import or a conversation's message), `records` (the events it may record: on a record it holds, by the entity methods and domain objects it calls at any depth — every branch counted —, and the event each entity it writes names for that way of writing — `change_event` for a save, `delete_event` for a removal, `archive_event`, `restore_event`, a message's `event_class`), `calls` (each message it sends through another context's bus or `self.feature_bus` — built in the call, answered by a helper annotated with the Command, or a Command handed the bus, `Query(…).pages(self.billing, …)`: `{through, context, command}`), `command` and `response` (each `{class, fields}`, the fields with their types; the response as its handler declares it — `execute`, the DTO's type, or the method that takes the Command —, `{class: "None"}` for nothing, `null` when nothing says), `replaces` (the handlers `replaces=` took the place of), `as_system` (how often), `purpose` (the first sentence of the Command's docstring, else the handler's; for an interaction's operation, its method's, else the Command's, else the interaction's — a docstring that opens with numbered steps, or that documents a field (``` ``id``: … ```), says no purpose), `location` (`path:line`), `source_read` (`false`: the source could not be read, so the facts from it are unknown, not empty); with a guard, `access` and `access_kind` (`requires`, `authenticated`, `open`); an event handler's `reacts_to`; with a gateway among the targets, `exposed` (each `{gateway, method, path}` or `{gateway, name}` a client reaches it by, empty when none serves it); an interaction's `interaction`, `delegates_to_feature` and `operation` — each operation read alone: its method, on the class that defines it, and the methods it calls (`self._invoice(…)`, `super()._invoice(…)`) as Python dispatches them on the registered class — a subclass's override over its base's, `super()` past the calling method's class —, each name resolved in the module of the class it is written in, a local known by what it is made from (`Model(…)`, `Model.get(…)`, `repository.get(Model, …)`, a method annotated to return the model). An operation the framework generated is listed only by `kind`, `handler`, `interaction`, `operation`, `command`, `response`, `location` (its interaction's) and its access: the interaction's facts are told on the operations its class wrote (`member`, `kind`, `generated` — written by the framework: start, read, list, presence, heartbeat, history). An event handler is listed under the event's wire name. |
| `entities` | By class name, owned by the context whose bus bound its Active Record mixin (`active_record_mixins`) — else the one that tags, hooks or rules it; an entity another context owns is only `{foreign, context, use_cases}`. Found from the models bound, the use cases' entity tags, the hooks (a hook on a mixin brings the entities inheriting it) and the record and field rules — a rule on another context's entity, one guard shared by every bus, is told in that context alone. Each: `purpose`, `location`, `module`, `event_log` (a `DomainEvent` kept as the context's event table, not an aggregate), `mixins` (the application's classes it inherits, its Active Record binding aside), `fields` (each field the application declares — the framework's aside — with its `type`, the first sentence of the docstring under it as `purpose`, and `declared_in` when a mixin declares it), `active_record`, `hooks`, `use_cases`, `records` (event names: its methods' own, those it names as a class attribute for the framework to record — `change_event`, `event_class` —, and those its context's use cases record on it), `record_rules` (`name`, `granted_by`, `within`, `declared_at` — the `path:line` of the project's call that declared it), `field_rules` (`read`, `change`, `declared_at` per field). |
| `events` | By wire name: `class`, `purpose`, `location`, `deliverable`, `recorded_by` (aggregates whose methods record it), `recorded_in` (use cases that record it on a record they hold), `handled_by` (each `{context, use_case, handler}`, matched by the event's wire name, as dispatch does, whatever class the handler declares). |
| `dependencies` | By name: `kind` `bounded_context` with its `context`; `repository` with `transacts`, `analyzes`, `writes_in_bulk`, `extends`, `engine` (`StoreCapabilities`), `publishes_on_commit`, `hooks` (those in force); `component` with its `type`. |
| `guarded`, `tenancy` | Whether an `AccessControl` guards the bus; what its `Tenancy` describes, or `None`. |

**The composition**:

| Key | Holds |
|---|---|
| `integrations` | One entry per `from`, `to` and `by` (`bus`, `active_record`, `event`), with the `use_cases` that make it (for an event, the handlers' identities in the receiving context); a `bus` edge also lists the Commands the other context `receives`. Focused on a context, an edge it takes no part in keeps only `from`, `to` and `by`. |
| `patterns` | `use_case_kinds`, `access`, `reads`, `data_rules`, `reaching_past_the_caller` (`as_system` against `within`), `interaction_writes` (`feature`, `operation`, `both`), `events` (`deliverable`, `recorded`), `integrations`: each `mechanisms` and `effective`. Use cases are counted once per handler class; access once per Command. |
| `summary` | The map counted by category: `contexts`; `entities` (`total`, `active_record`, `with_hooks`, `with_record_rules`, `with_field_rules`, `event_logs` — counted apart from `total`); `use_cases` (`total` and `by_kind` per Command written — the operations an interaction generates aside, counted in `generated` —, `handlers_by_kind` per handler class, `untagged` — how many are tagged with no entity — and `untagged_use_cases`, which, `by_entity`: each `context.Entity` with its use cases per kind); `access`; `exposure` (with a gateway: `served`, and `internal`, the use cases no gateway serves; else `null`); `events` (`total`, `deliverable`, `handlers` per wire name, `without_handler`); `data_rules` (`record_rules`, `field_rules`, `as_system` — handlers that reach past the caller —, `within_commands`); `integrations` per kind. |
| `complexity` | How far the composition strays from one pattern per question, to compare two versions of it: `dispersion = Σ (effective − 1)` over the questions answered at all (0 when each has one pattern), `widest` (the question that strays most), `effective` per question, `problems` (how many), and the same per context in `by_context`. Read it with `python -m sincpro_framework.entrypoints architecture app.main:billing \| jq .complexity`. |
| `problems` | Sorted sentences: the guards' and the interactions' own checks, each group of contexts that call one another in a cycle (found in one pass, Tarjan's algorithm), deliverable events nobody publishes, Active Record reads of another context's model. |

## What it does not do

- It reads what the source declares where the runtime cannot tell: a dependency reached through
  a helper, a model read under another name or a rule built at runtime is not seen. A class
  without a readable source (built at runtime) contributes no source facts. A local whose class
  neither its construction nor an annotation names is unknown, and so is what is saved from it.
- It does not tell branches apart: an `if` that records one of two events lists both, and an
  entity's `change_event` is listed wherever the entity is saved (its `delete_event` wherever it is removed) — an overestimate: a first
  save, and a save that changes no tracked field, record none.
- It lists the calls a use case sends itself, not those of the use cases it calls: an
  interaction that calls a Feature that calls another context names the Feature alone.
- It does not run the conversations' startup check, which reads the store: the map touches no
  database.
- It does not judge a pattern. A high effective number on `use_case_kinds` is expected; on
  `reads` or `interaction_writes` it marks where a team chose more than one way.
- The view leaves out what the map keeps for completeness: each Command's and response's fields,
  every route, the generated operations one by one. Read the map — or `--review --full` — when
  a change needs them.
- It maps the buses it is given: a context hosted elsewhere is a bus dependency of the caller,
  not a context of the map.

[Implementation](../../sincpro_framework/entrypoints/services/architecture.py) ·
[the facts](../../sincpro_framework/entrypoints/services/architecture_facts.py) ·
[the measures](../../sincpro_framework/entrypoints/services/architecture_measures.py) ·
[the view](../../sincpro_framework/entrypoints/services/architecture_view.py) ·
[tests](../../tests/entrypoints/test_architecture.py) ·
[the view's tests](../../tests/entrypoints/test_architecture_view.py)
