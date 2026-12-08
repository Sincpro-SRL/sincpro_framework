# Discussion on a record — recipe

The full page is `docs/discussion/README.md`. `sincpro_framework.discussion` is an opt-in module: the core never imports it. This is the shape to copy.

## 1. Domain: the context's comment, amendment and base

```python
from dataclasses import dataclass

from sincpro_framework.ddd import DomainEvent, Entity
from sincpro_framework.discussion import CommentAmended, CommentPosted, DiscussionMixin


@dataclass(kw_only=True)
class SalesEvent(DomainEvent):
    name = "sales.v1.event"


@dataclass(kw_only=True)
class SalesComment(CommentPosted, SalesEvent):
    name = "sales.v1.comment"


@dataclass(kw_only=True)
class SalesCommentAmended(CommentAmended, SalesEvent):   # leave it out: append-only
    name = "sales.v1.comment_amended"


class SalesEntity(DiscussionMixin, Entity):
    comment_event = SalesComment
    amendment_event = SalesCommentAmended
```

## 2. Infrastructure: the event table takes the comment columns

```python
from sincpro_framework.data_layer.orm import map_events, template_table
from sincpro_framework.discussion.adapters.tables import comment_columns

sales_events = template_table.event_table(
    "sales_events", mapper_registry.metadata, *comment_columns()
)
map_events(mapper_registry, SalesEvent, sales_events)
```

Without them, `map_events` raises `ProgrammingError`: a filter on a field in the payload is dropped, so the read could not work.

## 3. Use cases: three DTOs, one Feature

```python
from sincpro_framework.ddd import ResponsePaginatedQuery
from sincpro_framework.discussion import AmendComment, EntityDiscussion, PostComment, Timeline


class ResponseSalesComment(DataTransferObject):
    comment: SalesComment


class ResponseOrderTimeline(ResponsePaginatedQuery):
    events: list[SalesEvent]


class CommandCommentOrder(PostComment[Order, ResponseSalesComment]): ...
class CommandAmendOrderComment(AmendComment[Order, ResponseSalesComment]): ...
class QueryOrderTimeline(Timeline[Order, ResponseOrderTimeline]): ...


@sales.feature([CommandCommentOrder, CommandAmendOrderComment, QueryOrderTimeline])
class OrderDiscussion(EntityDiscussion[Order]):
    def reads_internal(self, dto) -> bool:
        return "staff" in (self.context.get("roles") or [])

    def files_of(self, dto) -> list[StoredFile]:
        return [self.uploads.stored(name) for name in dto.files]   # the project's object storage

    def discard_files(self, files, dto) -> None:      # the comment was not stored
        for file in files:
            for key in file.keys:
                self.uploads.delete(key)
```

## Mistakes

- **Writing an edit in place.** A comment row never changes: `order.amend(...)` /
  `AmendComment` record a `CommentAmended`; the timeline folds them.
- **Saving the record to post through the bus.** `EntityDiscussion` saves the comment alone on
  purpose: the record's version and `before_save` stay untouched.
- **Filtering notes after the page.** `reads_internal` is applied in the query; a page cut first
  and filtered after is short and its cursor wrong.
- **Expecting a field added to the command to vanish or to be ignored.** A field the project adds to its
  `PostComment` reaches the comment when the comment class declares it too (`comment_fields`).
- **Storing uploads in `files_of` without `discard_files`.** A note refused, a message too long
  or a save that failed leaves the files it took in storage; `discard_files` removes them.
- **Expecting rules by default.** Notes and changes are open to whoever reads the record until
  the Feature overrides `reads_internal` / `writes_internal` / `may_amend`.
- **A chat as a discussion.** A conversation under a channel, with participants and read
  positions, is not a record's discussion; both share `MessageContent` only.
