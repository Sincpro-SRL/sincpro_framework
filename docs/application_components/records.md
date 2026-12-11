# Record operations

A record component registers a family of operations for a model. The project supplies the
entity, repository, policies and business overrides. The component supplies typed DTOs and
reuses the query, edit or import machinery across entities.

## Where does a generic edit stop?

Metadata can tell an editor which fields an invoice exposes. It cannot tell Billing whether an
invoice may be posted after the accounting period closes. Use record operations for the edits
their declared policies cover. Give a transition such as posting an explicit use case that
checks the business invariant.

| Component | What it composes | What the project still decides |
|---|---|---|
| `EntityReads[T]` | Get, search, history, preview and other read roles from model and repository | Visibility, defaults, response fields and supported reads |
| `EntityEdits[T]` | Read and edit operations, draft state and relevant archive lifecycle | Permitted fields, when to validate, access and final write invariants |
| `EntityImports[T]` | Reads and import flow over accepted inputs | Field mapping, business validation and recovery for rejected rows |
| `EntityConversation[T]` | Record messages and conversation operations | Audience, permissions and configured notification channels |

[Criteria](../core/persistence/criteria.md) defines the read question. The runtime model
can supply entity defaults and references. A DTO may override supported read options for
the current call. [Repository access](../core/persistence/access.md) determines the
authorized scope. Test list, counts, reads by ID and mutations against the same rule.

## Compose an edit

A user can request a preview, keep working values as a draft and activate them as a write.
The command and the component decide which stage is requested. Persisted versions, draft
versions and field-level access apply at different points. Apply domain values before saving
through the repository, and honor domain rules even when the client supplies values that
passed a preview earlier.

When exposing the component, inspect the [resource binding](../entrypoints/resources.md)
and the [operation contract](../entrypoints/contracts.md). Registering many DTO roles gives a
host a surface it can choose to publish.

[Read implementation](../../sincpro_framework/ddd/reads/) ·
[Edit implementation](../../sincpro_framework/ddd/editing/) ·
[Framework read tests](../../tests/entrypoints/test_framework_reads.py) ·
[Drafts](drafts.md)
