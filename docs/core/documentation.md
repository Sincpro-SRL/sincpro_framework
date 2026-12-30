# Maintain the documentation

This guide is for whoever changes the framework or its documentation. It defines where a
specification lives, the fixed template every component page follows, the rules executable
examples obey, and the checks a change passes before review.

The documentation serves two readers at once. An engineer new to a component needs to understand
the problem it solves, the industry concept behind it and why Sincpro implements it the way it
does. An engineer already using it needs the exact public names, options and guarantees. Every
component page answers both, in that order.

## Where a specification lives

Each contract has one owning page at a stable path under one of three sections:

| Section | Owns |
|---|---|
| [Core](README.md) | The domain model, the bus and its execution, the execution context, composition, failures, settings and persistence. |
| [Application components](../application_components/README.md) | Reusable behavior a service composes: records, drafts, interactions, pipelines, events, identity, reliability, observability. |
| [Entrypoints](../entrypoints/README.md) | How an operation meets a caller or a trigger: gateways, queues, schedules, workers, remote contexts, deployment. |

A page that explains a composition links to the owning page instead of restating its contract.
A new page is added to the page table of [the documentation home](../README.md#every-page) and of
its section README in the same change.

<a id="document-a-change"></a>

## Document a change at its owner boundary

A change to a promise updates the page that owns that promise in the same pull request.

| Change | Update in the same PR |
|---|---|
| A context field, scope or propagation rule changes | The context specification, affected composition examples and a test at the scope or process boundary |
| A facility changes its store or failure policy | The owning facility page, its provider conditions and a failure or recovery example |
| A Feature changes its public DTO or wire binding | The owning operation page, the published contract snapshot and an invocation through the affected gateway |
| A persistence schema changes what a store holds | The [migrations](persistence/migrations.md) page and the page of the component that owns the store, with a test that verifies the schema |
| A new public name appears | [Public names](../public-names.md), with `make public-names`: its line is the first sentence of its docstring. The Reference table of its owning page, when a reader of that page writes it |

For example, when a draft's storage choice changes, **which store is selected** is explained under
[context store selection](context.md#store-selection), and **what happens to the working values
and version checks** under [Drafts](../application_components/drafts.md#versioning). The gateway
page only links to those behaviors when it describes the HTTP response.

## The present, only

A page describes what the framework does at this revision. It carries no "before and after", no
"previously", no deprecated aliases, no upgrade guides and no migration notes for consumers. The
history of a behavior lives in git: a service pinned to an older release reads the specification
at that tag, at the same path. Plans and proposals live in the issue tracker; a page gains a
section when the behavior ships.

<a id="component-page-template"></a>

## The component page template

Every component page follows the same sections in the same order. Headings are phrased
naturally for the component; a section is left out only when it is truly empty for it.

| # | Section | What it contains |
|---|---|---|
| 1 | **The problem** | A concrete business scenario (an invoice, a payment, a ticket sale, a chat, stock) in a few short paragraphs, and what goes wrong without this component. |
| 2 | **The engineering concept** | The concept's name in the industry with a link to its canonical source: Fowler's catalogs, Evans or Vernon, Hohpe and Woolf, Nygard, microservices.io, an RFC, a protocol specification. Only sources that exist, at stable URLs; each one also appears in the [bibliography](references.md#bibliography). |
| 3 | **How the industry solves it, and the alternatives** | Two to four known approaches or tools (Django, Spring, Celery, Temporal, NestJS, Odoo, Kafka or RabbitMQ semantics) and their trade-offs, usually as a table. |
| 4 | **How Sincpro does it, where it differs, and why** | The decisions and the reason for each, verified against the current code. |
| 5 | **A flow diagram** | A `mermaid` diagram for any non-trivial flow: request to handler to commit, publish to broker to inbox to handler, caller to remote host. |
| 6 | **Executable example** | Python blocks that run top to bottom as one module, with `assert` lines that prove what the text claims. See [executable examples](#executable-examples). |
| 7 | **Reference** | The public API as tables: classes, methods, options, `StrEnum` members, errors raised and guarantees. Every name exists in `sincpro_framework/`. |
| 8 | **What it does not do** | Honest boundaries and known limits. |
| 9 | **Links** | Implementation and tests, as relative links on the last line. |

A page skeleton:

```text
# <Component name>

<one paragraph: what it is and the decision it helps the reader make>

## The problem
## The engineering concept
## How the industry solves it, and the alternatives
## How Sincpro does it, and why
   <mermaid flow diagram>
## Executable example
   <python blocks, run as one module>
## Reference
## What it does not do
<links to implementation and tests>
```

Index pages (the documentation home and the three section READMEs) and guides such as this one
follow their own shape: they route the reader to the owning pages.

<a id="executable-examples"></a>

## Executable examples

Every `python` block of a page is concatenated, in order, into one module that the documentation
tests write to disk and import. The example a reader copies is therefore the example that ran.

1. **Register the page.** Add the page to the runnable list in
   [`tests/docs/test_persistence_guide.py`](../../tests/docs/test_persistence_guide.py). A page that
   needs an optional extra (`fastmcp`, `grpc`, `faststream`, `sqlalchemy`) calls
   `pytest.importorskip("<module>")` in its test, so a suite without the extra skips it instead
   of failing.
2. **Run locally, no network.** Use in-memory stores, `SyncQueue`, in-process gateways with
   Starlette's `TestClient`, and loopback only when a wire needs a socket.
3. **Prove the text.** Each claim the prose makes about behavior has an `assert` in a block.
4. **Separate output from code.** Printed output, configuration files and shell commands go in
   `text`, `yaml` or `bash` blocks; only runnable code goes in `python` blocks.
5. **Follow the house style.** No `import ... as`; no keyword-only `*,` in signatures;
   closed option sets as `StrEnum` members, never string literals; a value is a
   `DataTransferObject`, and `@dataclass` is for
   [what a DTO cannot be](features.md#declare-a-value-a-dto-or-a-dataclass) — an entity, a domain
   event.

Every `from sincpro_framework... import ...` line in a page, inside or outside a block, must
resolve; `tests/docs/test_doc_imports.py` checks each one.

## Write for the reader

- **English, affirmative, precise.** Say what the framework does: "the inbox marks the delivery in
  the same transaction as the handler's writes". Use "can" or "may" only for a real condition.
  Short sentences, one idea per paragraph.
- **Code identifiers verbatim.** A name in backticks is a name a reader can grep.
- **Describe what is carried.** A page states which values travel, are stored or are logged.
  Security and data-handling policy belong to the project that composes the service.
- **Name the guarantee's owner.** When describing concurrency, permissions, transactionality or
  recovery, name the adapter and the configuration that establish the guarantee, and link the
  focused test or implementation.
- **As long as needed to teach.** A deep component page is typically 200 to 450 lines; an index
  page stays short and links.

## Anchors and links

A behavior that other pages link to gets an explicit, stable anchor (`<a id="..."></a>`) above its
heading, so rewording the heading does not break the link. Before removing or renaming an anchor,
search `docs/` and the root `README.md` for links to it and update them in the same change.
Every relative link resolves to a file in the repository; `tests/docs/test_doc_links.py` checks
local links and anchors without touching the network.

## Review and publish

1. Read the page at the revision the reader uses. Take public names from imports and tests, and
   compare deployment claims with the chosen provider.
2. Run the documentation tests: `pytest tests/docs` covers local links, anchors, import paths
   and every registered executable page.
3. Check the page from the [documentation home](../README.md) and from the pages that link to it.
4. Keep one specification of the supported behavior; git tags keep the earlier ones.

The `docs/` tree is maintained with source changes. [OpenWiki](../../openwiki/INSTRUCTIONS.md) is
an evidence index generated separately with `make docs`. It locates source and tests; when a
generated page disagrees with a maintained specification, the specification and the current code
decide.

## Reference

| Item | Where |
|---|---|
| Runnable page list | [`tests/docs/test_persistence_guide.py`](../../tests/docs/test_persistence_guide.py) |
| Link and anchor check | [`tests/docs/test_doc_links.py`](../../tests/docs/test_doc_links.py) |
| Import path check | [`tests/docs/test_doc_imports.py`](../../tests/docs/test_doc_imports.py) |
| Every public name | [Public names](../public-names.md), checked by [`tests/core/test_public_names.py`](../../tests/core/test_public_names.py) |
| Bibliography | [Industry sources](references.md#bibliography) |
| Page index | [Every page and its question](../README.md#every-page) |
