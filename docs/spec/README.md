# Framework specifications

A specification defines a capability at this revision: its responsibility, observable behavior,
composition points, guarantees and evidence. Use the links below to cite that behavior from a
design discussion, an implementation PR or an agent's answer.

## Index

| Area | Specifications |
|---|---|
| Core | [Core map](core/README.md), [use-case execution](core/execution.md), [execution context and stores](core/execution-context.md) |
| Persistence and model | [Persistence](persistence.md), [model and expressions](model.md), [extensibility](extensibility.md) |
| Application capabilities | [Capability map](application/README.md), [drafts](application/drafts.md), [integration](integration.md) |
| Entrypoints | [Gateway and trigger contracts](entrypoints/README.md) |

Existing specifications may contain implementation status tables. Use the status of the relevant
capability, alongside its evidence, when a page also discusses design work in progress.

<a id="maintenance"></a>

## Maintain a specification

1. **Give each behavior an owner.** Explain execution scope in the context specification, draft
   ownership in the draft specification and error rendering in the relevant gateway reference.
   Link to the owner from examples and adjacent capabilities.
2. **Give durable references to public behavior.** Use a stable page path and an explicit Markdown
   HTML anchor such as `store-resolution` for contracts that other pages cite. Treat a rename as
   a link migration. Use a release tag or commit when a citation must identify an exact revision.
3. **State the conditions.** Name the API, the default, and the dependencies that change the
   guarantee. For stateful capabilities, describe ownership, lifespan, isolation and failure.
4. **Link the evidence.** Prefer public symbols and focused tests that assert the stated behavior.
   Distinguish a unit test from a multi-replica or provider-specific verification. Label proposed
   behavior and verification gaps explicitly.
5. **Update the same page in the PR that changes the behavior.** Update its reference examples and
   tests as appropriate. Record upgrade steps when consumers must act. Git supplies older revisions.

A [handbook](../handbook/README.md) teaches the model through a small number of decisions. A
[reference page](../reference.md) helps someone use a concrete API or adapter. A specification
provides the address those documents share when they describe the same behavior. Historical
design proposals remain in the repository history and [historical documents](../prd/) for research.
