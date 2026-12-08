"""A comment posted on a record through the bus: stored alone, so the record is not written — its
version does not move and its `before_save` does not run. A comment does not change the record;
writing it would conflict with whoever edits the record at the same time.
"""

from collections.abc import Mapping
from typing import Any

from sincpro_framework.ddd import IRepository
from sincpro_framework.discussion.domain import exceptions
from sincpro_framework.discussion.domain.comment import CommentPosted
from sincpro_framework.discussion.domain.discussion_mixin import DiscussionMixin
from sincpro_framework.discussion.services.comments import stored_comment
from sincpro_framework.messages.content import MessageContent


def post(
    repository: IRepository,
    record: DiscussionMixin,
    content: MessageContent,
    internal: bool,
    reply_to: str,
    author_name: str,
    reads_notes: bool,
    writes_notes: bool,
    fields: Mapping[str, Any],
) -> CommentPosted:
    """`content` posted on `record` and stored, as the record stamped it.

        post(repository, order, MessageContent(body="I paid"), False, "", "Ana", True, True, {})
            ->  ShopComment(body="I paid", author_name="Ana", …), stored
        post(…, {"priority": "high"})   ->  ShopComment(priority="high", …)
        post(…, internal=True, …, writes_notes=False)   ->  raises CommentRefused

    1. A note only from who writes notes.
    2. A reply answers a comment of this record the caller reads, quoted as its amendments
       left it.
    3. The record posts it (`comment`) with the context's own `fields` — its content checked
       there.
    Final: the comment saved alone.
    """
    if internal and not writes_notes:
        raise exceptions.CommentRefused("You may not write internal notes here.")
    parent = None
    if reply_to.strip():
        stored, amendments = stored_comment(repository, record, reply_to, reads_notes)
        parent = stored.amended(amendments)
    posted = record.comment(
        body=content.body,
        format=content.format,
        files=content.files,
        blocks=content.blocks,
        mentions=content.mentions,
        internal=internal,
        reply_to=parent,
        author_name=author_name,
        **fields,
    )
    repository.save(posted)
    return posted
