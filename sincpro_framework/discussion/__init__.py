"""`sincpro_framework.discussion` — what people say on a record, opt-in and decoupled: the core
does not import it, and a context that never names it pays nothing.

    class SalesEntity(DiscussionMixin, Entity):          once, on the context's base
        comment_event = SalesComment
        amendment_event = SalesCommentAmended

    order.comment("I paid", files=[proof])               the explicit way: saved with the record
    sales(CommandCommentOrder(id=order.id, body="I paid"), ResponseSalesComment)   or the bus

    events = template_table.event_table("sales_events", metadata, *comment_columns())

| Piece | What it is |
|---|---|
| `CommentPosted`, `CommentAmended` | a comment and a change to it, mixed into the context's event and stored in its event table |
| `Amendment`, `Quote`, `Reaction` | what a change does; the comment a reply quotes; one emoji and who reacted with it |
| `DiscussionMixin` | a record people comment on: `comment(...)`, `amend(...)` |
| `PostComment`, `AmendComment`, `Timeline`, `DiscussionRole` | the use cases' DTO bases and the role each gives its operation in the contract |
| `EntityDiscussion` | the Feature that answers them: who reads and writes notes, who changes a comment, the name a comment is signed with, how uploads become files — each a method to override |
| `CommentRefused` | a write the caller may not make (403) |
| `comment_columns` | the two columns the event table adds — in `discussion.adapters.tables`, as it needs SQLAlchemy |

    domain/         the comment, its amendments, the mixin, what it refuses
    services/       the timeline's read and a comment's lookup
    adapters/       the event table's columns (SQLAlchemy)
    entrypoint/     the DTO bases and EntityDiscussion, the facade

What a comment says is `sincpro_framework.messages`, the shape a chat speaks too.
"""

from sincpro_framework.discussion.domain.comment import (
    Amendment,
    CommentAmended,
    CommentPosted,
    Quote,
    Reaction,
)
from sincpro_framework.discussion.domain.discussion_mixin import DiscussionMixin
from sincpro_framework.discussion.domain.exceptions import CommentRefused
from sincpro_framework.discussion.entrypoint.entity_discussion import (
    AmendComment,
    DiscussionRole,
    EntityDiscussion,
    PostComment,
    Timeline,
)

__all__ = [
    "AmendComment",
    "Amendment",
    "CommentAmended",
    "CommentPosted",
    "CommentRefused",
    "DiscussionMixin",
    "DiscussionRole",
    "EntityDiscussion",
    "PostComment",
    "Quote",
    "Reaction",
    "Timeline",
]
