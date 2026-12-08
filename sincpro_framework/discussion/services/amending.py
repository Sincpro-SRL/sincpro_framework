"""A change to a comment through the bus — an edit, a deletion or a restoration, a pin, a
reaction —, stored as one more event that names the comment: the comment's row never changes.
"""

from collections.abc import Callable

from sincpro_framework.ddd import IRepository
from sincpro_framework.discussion.domain import exceptions
from sincpro_framework.discussion.domain.comment import Amendment, CommentPosted
from sincpro_framework.discussion.domain.discussion_mixin import DiscussionMixin
from sincpro_framework.discussion.services.comments import stored_comment
from sincpro_framework.messages.content import MessageContent


def amend(
    repository: IRepository,
    record: DiscussionMixin,
    comment_id: str,
    amendment: Amendment,
    content: MessageContent,
    emoji: str,
    reads_notes: bool,
    may_amend: Callable[[CommentPosted, Amendment], bool],
) -> CommentPosted:
    """The change stored, and the comment answered as it left it.

        amend(repository, order, "0193…", Amendment.PINNED, MessageContent(), "", True, anyone)
            ->  ShopComment(pinned=True, …)

    1. The comment is one of the record's the caller reads, folded with its amendments.
    2. The caller may make this change (`may_amend`, the project's), else `CommentRefused`.
    3. The record amends it (`amend`) — an edit's content checked there; another change
       carries none.
    Final: the amendment saved alone; the comment with every amendment applied.
    """
    stored, amendments = stored_comment(repository, record, comment_id, reads_notes)
    current = stored.amended(amendments)
    if not may_amend(current, amendment):
        raise exceptions.CommentRefused(f"You may not {amendment} this comment.")
    edit = content if amendment is Amendment.EDITED else MessageContent()
    change = record.amend(
        current,
        amendment,
        body=edit.body,
        format=edit.format,
        files=edit.files,
        blocks=edit.blocks,
        mentions=edit.mentions,
        emoji=emoji,
    )
    repository.save(change)
    return stored.amended([*amendments, change])
