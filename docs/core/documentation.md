# Maintain an engineering specification

The documentation should help a reader make a decision, implement it and verify what
happens when the system runs. Keep the source of each contract at one stable path under
Core, Application Components or Entrypoints. Use adjacent pages to link to that contract
when explaining a composition.

<a id="document-a-change"></a>

## Document a change at its owner boundary

| Change | Update in the same PR |
|---|---|
| A context field, scope or propagation rule changes | The context specification, affected composition examples and a test at the scope or process boundary |
| A facility changes its store or failure policy | The owning facility contract, provider conditions and a failure or recovery example |
| A Feature changes its public DTO or wire binding | The owning operation documentation, published contract snapshot and an invocation through the affected adapter |
| A migration changes consumer requirements | The specification at the new revision and the upgrade steps, with affected versions and a way to verify the transition |

For example, when a draft's storage choice changes, explain **which store is selected**
under [context store selection](context.md#store-selection). Explain **what happens to the
working values and version checks** under [Drafts](../application_components/drafts.md#versioning).
The gateway page only needs to link to those behaviors when it describes the HTTP response.

## Make each page usable

A conceptual page opens with the decision it helps a reader make. A how-to identifies the
prerequisites, gives steps with visible results, and names the next boundary if the example
uses a local substitute. Reference material lists the public symbols and exact inputs or
outputs a reader needs to check. A long chapter can contain all three. Label them so the
reader can go directly to the part they need.

Use precise English and retain code identifiers verbatim. Give a behavior used across
chapters a stable explicit anchor. When moving it, update incoming links and the docs tests.
Link to focused tests or implementation when describing concurrency, permissions,
transactionality or recovery. Name the adapter and the configuration that establish the
guarantee.

## Record intent and proposed work

Open each capability with the problem its caller needs to solve. Describe who owns the
decision, what the caller can observe today and which conditions establish that behavior.
A reader choosing between drafts and interactions, for example, needs to know whether they
are saving editable values or participating in a named workflow with several operations.

When a tracked proposal would change that choice, add a short **Proposed work** section
to the owning page. Name the user-visible change and link to the issue or accepted design.
Keep schedules, implementation tasks and discussion in the tracker. On delivery, replace
the proposal with the shipped behavior, its conditions and its verification. If a proposal
closes without delivery, remove the pointer. A capability with no tracked change can
express its direction entirely through its current purpose.

Use the installed revision when answering a compatibility question. A service pinned to an
older release can read that tag's specification at the same path. The current page should
answer what an engineer building against this revision can rely on.

## Review and publish

1. Open the chapter at the revision the reader uses. Obtain public names from imports and tests,
   and compare deployment claims against the chosen provider.
2. Run the executable examples and any targeted integration tests. Label a sketch or partial
   configuration as such. Use a realistic full request or command for portable examples.
3. Check links and anchors from the documentation home, including links from other capabilities.
   Run `pytest tests/docs` for local links, import paths and executable examples.
4. Keep upgrade instructions for supported transitions. Git tags retain the older specifications.

The `docs/` tree is maintained with source changes. [OpenWiki](../../openwiki/INSTRUCTIONS.md)
is an evidence index generated separately with `make docs`. Use it to locate source and tests.
When a generated page cites an earlier revision, check the maintained specification and
current code.
