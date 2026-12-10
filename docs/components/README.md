# Application components

A component is built in, answers many DTOs, and is configured — not written again. It sits where a
use case sits (a `Feature` or an `ApplicationService` on the bus) and decides a whole behaviour of
one entity or one process. The layers and every decorator are in [core/layers.md](../core/layers.md).

Every page here follows the same eight parts, in this order:

1. **What it is for** — and what to use instead.
2. **What the project writes.**
3. **What it gets** — the operations, their DTOs and roles.
4. **Its REST resource.**
5. **Its events and notices.**
6. **What to override, and what not.**
7. **The trace of one request.**
8. **What `find_problems` checks.**

| Component | Page | Depth |
|---|---|---|
| `EntityReads[T]` | [entity-reads.md](entity-reads.md) | [persistence](../persistence/README.md) |
| `EntityEdits[T]` | [entity-edits.md](entity-edits.md) | [drafts](../core/drafts.md) |
| `EntityImports[T]` | [entity-imports.md](entity-imports.md) | [persistence](../persistence/README.md) |
| `EntityConversation[T]` | [entity-conversation.md](entity-conversation.md) | [conversations](../conversations/README.md) |
| `Interaction[State]` | [interaction.md](interaction.md) | [interactions](../interactions/README.md) |
| `Pipeline` | [pipeline.md](pipeline.md) | [core/pipelines.md](../core/pipelines.md) |
