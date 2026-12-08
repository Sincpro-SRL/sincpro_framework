"""A record's discussion: comments, notes and replies on a record, beside its history.

    comment.py              CommentPosted, CommentAmended — facts of the record, in the
                            context's event table; `Amendment`, `Quote`, `Reaction`
    discussion_mixin.py     DiscussionMixin — `record.comment(...)` and `record.amend(...)`
    entity_discussion.py    PostComment, AmendComment, Timeline — answered by EntityDiscussion

What a comment says is `sincpro_framework.ddd.messages`, the same shape a chat speaks.
"""

from sincpro_framework.ddd.discussion.comment import (
    Amendment,
    CommentAmended,
    CommentPosted,
    Quote,
    Reaction,
)
from sincpro_framework.ddd.discussion.discussion_mixin import DiscussionMixin
from sincpro_framework.ddd.discussion.entity_discussion import (
    AmendComment,
    EntityDiscussion,
    PostComment,
    Timeline,
)

__all__ = [
    "AmendComment",
    "Amendment",
    "CommentAmended",
    "CommentPosted",
    "DiscussionMixin",
    "EntityDiscussion",
    "PostComment",
    "Quote",
    "Reaction",
    "Timeline",
]
