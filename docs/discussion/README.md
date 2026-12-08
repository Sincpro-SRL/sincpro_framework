# Discussion: comments on a record

A record people talk about — an order, an invoice, a ticket — holds a discussion: comments,
internal notes, replies, files, cards, and every change to them (an edit, a deletion, a pin, a
reaction). Its timeline is the record's history and its discussion in one page, newest first.

`sincpro_framework.discussion` is a module of its own: a project that imports it has a
discussion; the core never imports it.

A comment is a **domain event of its record**: it is stored in the context's event table, beside
what the system did, and a change to it is one more event that names it. Nothing else is stored.

```python
from dataclasses import dataclass

from sincpro_framework.data_layer.orm import map_events, template_table
from sincpro_framework.ddd import DomainEvent, Entity, ResponsePaginatedQuery
from sincpro_framework.discussion import (
    AmendComment, Amendment, CommentAmended, CommentPosted, DiscussionMixin, EntityDiscussion,
    PostComment, Timeline,
)
from sincpro_framework.discussion.adapters.tables import comment_columns
from sincpro_framework.sincpro_abstractions import DataTransferObject


@dataclass(kw_only=True)
class SalesEvent(DomainEvent):                       # the context's one event base
    name = "sales.v1.event"


@dataclass(kw_only=True)
class SalesComment(CommentPosted, SalesEvent):
    name = "sales.v1.comment"


@dataclass(kw_only=True)
class SalesCommentAmended(CommentAmended, SalesEvent):
    name = "sales.v1.comment_amended"


class SalesEntity(DiscussionMixin, Entity):          # once, on the context's base
    comment_event = SalesComment
    amendment_event = SalesCommentAmended


@dataclass
class Order(SalesEntity):
    customer: str = ""
```

The table is the context's event table with the two columns `comment_columns()` adds:

```python
sales_events = template_table.event_table(
    "sales_events", mapper_registry.metadata, *comment_columns()
)
map_events(mapper_registry, SalesEvent, sales_events)
```

## Two ways to write a comment

**Explicitly, on the record.** A comment is recorded like any other fact, and saving the record
stores it in the same transaction:

```python
comment = order.comment("I paid", files=[proof])
note = order.comment("Margin is low", internal=True)
answer = order.comment("Thanks!", reply_to=comment)
order.amend(comment, Amendment.REACTED, emoji="👍")
repository.save(order)
```

**Through the bus.** Three commands and one Feature, written once:

```python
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
        return "staff" in (self.context.get("roles") or [])     # notes for the staff alone
```

```python
sales(CommandCommentOrder(id=order.id, body="I paid"), ResponseSalesComment)
sales(CommandAmendOrderComment(id=order.id, comment_id=c.id, amendment=Amendment.PINNED), ...)
sales(QueryOrderTimeline(id=order.id), ResponseOrderTimeline)
```

`PostComment` reads the record within the caller's reach, then saves the comment **alone**: the
record is not written, so its version does not move and its `before_save` does not run. A
comment that is also a `DeliverableEventMixin` is published on commit like any other event.

`EntityDiscussion` is an `EntityReads`: the same Feature answers `Get`, `Search` and
`DomainEvents` of the record when they are listed on it. `DomainEvents` is the raw history an
audit reads — every comment as it was written, every amendment — and it leaves the notes out for
a caller who does not read them, as the timeline does. A plain `EntityReads` knows nothing of
notes: list a discussed record's `DomainEvents` on its `EntityDiscussion`.

## What a message holds

`CommentPosted` is a `MessageContent` (`sincpro_framework.messages`), the content shared by
every kind of message:

| Field | What it is |
|---|---|
| `body` + `format` | The text, as sent: `BodyFormat.TEXT`, `MARKDOWN` or `HTML`. `plain()` is the text without its markup |
| `files` | `StoredFile`s — the bytes are in object storage, the row holds their reference |
| `blocks` | Cards, discriminated by `kind`: `RecordBlock`, `ActionsBlock`, `FieldsBlock`, `ApprovalBlock`, `AudioBlock`, `VideoBlock`, `EventBlock`, `LinkBlock`, `TemplateBlock`, `CustomBlock` |
| `mentions` | `EntityRef`s of other records |

A message says something when it has a text, a file or a card. `checked()` trims the text and
refuses an empty message or one over the class's limits (`body_max`, `files_max`, `blocks_max`,
`mentions_max`); a context lowers or raises them as `ClassVar`s on its own comment.

A card nobody foresaw is a `CustomBlock(type="…", data={…}, fallback="…")`: a screen that knows
`type` draws it, any other shows `fallback`.

## Amendments: a comment never changes in place

An edit, a deletion, a restoration, a pin and a reaction are each a `CommentAmended` with the
comment's id in `target_id` and what it does in `amendment` (`Amendment.EDITED`, `DELETED`,
`RESTORED`, `PINNED`, `UNPINNED`, `REACTED`, `UNREACTED`). A read folds them onto the comment
(`comment.amended(amendments)`), oldest first:

```text
"I paid", edited to "I paid twice", pinned, 👍 by ana and luis
    -> body "I paid twice", edited_at set, pinned, reactions [👍 2 (ana, luis)]
deleted                   -> deleted_at set, its content left out of every answer
deleted, then restored    -> as it was
```

The original row stays: an audit reads what was said first and every change after. A record whose
`amendment_event` is empty holds an append-only discussion: `amend` is refused.

## The timeline, a page at a time

`Timeline` answers the record's facts and comments, newest first:

1. One read of the event table by the record's index, leaving out every amendment and — for a
   caller who does not read notes — every note. The filter is on the wire names of the context's
   comment and amendment classes, so a fact, whose `internal` is empty, is always there.
2. One more read, `target_id IN (the comments on the page)`, for their amendments, folded onto
   each.

`facts=False` pages the comments alone — a conversation that draws the record's history apart
still gets full pages, filtered in the first read, never after it.

Two reads per page, the first page or the thousandth, whatever the table holds: the cursor of an
answer, sent back in the criteria, is the page before it. The caller's criteria is laid over the
timeline's — its filter adds, its order and page replace.

## What a project decides

Each decision is a method of `EntityDiscussion` it overrides:

| Method | Default | Decides |
|---|---|---|
| `reads_internal(dto)` | `True` | Whether the caller's timeline — and the record's `DomainEvents` answered by the same Feature — includes notes, and whether they may reply to one |
| `writes_internal(dto)` | `True` | Whether the caller may write a note — refused with `CommentRefused` |
| `may_amend(comment, amendment, dto)` | `True` | Who may change a comment — refused with `CommentRefused` |
| `author_name(dto)` | `""` | The name a comment is signed with, kept as it was when written |
| `comment_fields(dto)` | the fields the project added to its `PostComment` that its comment class declares too | The context's own fields of a comment, from the call |
| `files_of(dto)` | refuses any file | How the upload names a caller sent become `StoredFile`s — a project that takes files overrides it |
| `discard_files(files, dto)` | nothing | What becomes of the files `files_of` took when the comment or the edit is then not stored — a note refused, a message too long, a save that failed: a project that stores uploads in `files_of` removes them here |

Only the author edits, deletes and restores; anybody pins and reacts:

```python
    def may_amend(self, comment, amendment, dto) -> bool:
        if amendment in (Amendment.REACTED, Amendment.UNREACTED, Amendment.PINNED, Amendment.UNPINNED):
            return True
        return comment.actor == self.context.get(ContextKey.USER_ID)
```

A context's comment adds its own fields like any event: `priority: str = ""` on `SalesComment`
is passed as `order.comment("Urgent", priority="high")` and stored in the payload. Through the
bus, the same field on the command reaches it — `CommandCommentOrder(..., priority="high")`
with `priority: str = ""` on `CommandCommentOrder` —; a field only the command declares stays
the call's.

## Why it is built this way

**A comment is an event, not a table of its own.** The timeline a screen shows mixes what the
system did with what people said; with both in one table, under one index, a page is one read.
Two tables would be two reads merged in memory, and a cursor that cannot be one cursor.

**An amendment is an event, not an update.** An event table is append-only; an edit made in
place loses what was said, and a deletion loses that it was. Folding at read costs one indexed
read for the comments on the page.

**`internal` and `target_id` are columns.** A note is filtered in the database, never after the
page is cut — a page with its notes removed afterwards is short, and its cursor is wrong. The
core knows only that an event field with `metadata={"column": True}` must be a column: an event
class mapped to a table without one is refused when it is mapped (`ProgrammingError`), because
SQL would drop the filter and show notes to whoever reads.

**The comment is saved without the record.** A comment does not change the order: running the
order's `before_save`, moving its version and conflicting with a person editing it at the same
time would be wrong.

**A module, not the core.** Comments need records, events and reads, so the discussion depends on
the core; the core needs nothing of it. Its domain, services, tables and facade live in
`sincpro_framework/discussion`, and a test fails if the core imports it.

**A discussion on a record is not a chat.** A chat lives under a channel, has participants and
read positions, and exists without any record; a discussion belongs to its record. Both share
`MessageContent`, so a message is written and drawn the same way in either.
