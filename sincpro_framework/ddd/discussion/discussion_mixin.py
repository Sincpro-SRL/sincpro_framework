"""`DiscussionMixin`: a record people comment on.

    class ShopEntity(DiscussionMixin, Entity):          once, on the context's base
        comment_event = ShopComment
        amendment_event = ShopCommentAmended

    comment = order.comment("I paid", files=[proof])
    note = order.comment("Checked at the till", internal=True)
    answer = order.comment("Thanks!", reply_to=comment)
    order.amend(comment, Amendment.REACTED, emoji="👍")
    repository.save(order)                   the comments go with the record, published on commit

A comment is recorded on the record like any of its facts: saving the record stores it in the
context's event table, once, and a repository that publishes on commit hands it on when it is
also deliverable. Saving the comment alone (`repository.save(comment)`) stores it without
writing the record — what `EntityDiscussion` does, so a comment never runs the record's
`before_save` nor moves its version.
"""

from typing import TYPE_CHECKING, Any, ClassVar, cast

from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.discussion.comment import Amendment, CommentAmended, CommentPosted
from sincpro_framework.ddd.entity.entity_ref import EntityRef
from sincpro_framework.ddd.messages.blocks import Block
from sincpro_framework.ddd.messages.content import BodyFormat
from sincpro_framework.ddd.stored_file import StoredFile

if TYPE_CHECKING:
    from sincpro_framework.ddd.events.domain_event import DomainEvent

EMOJI_MAX = 32
"""The longest emoji a reaction takes — a sequence with its modifiers fits; a sentence does not."""


class DiscussionMixin:
    """A record that holds a discussion: comments, notes, replies, and their amendments.

    `comment_event` is the context's comment (a `CommentPosted`); without it the record has no
    discussion. `amendment_event` (a `CommentAmended`) is optional: without it a comment is
    never edited, deleted, pinned or reacted to — the discussion is append-only.
    """

    comment_event: ClassVar[type[CommentPosted] | None] = None
    amendment_event: ClassVar[type[CommentAmended] | None] = None

    if TYPE_CHECKING:
        id: str

        def record(self, event: DomainEvent) -> DomainEvent: ...

    def holds(self, comment: CommentPosted) -> bool:
        """Whether `comment` was posted on this record."""
        return comment.entity_type == type(self).__name__ and comment.entity_id == self.id

    def comment(
        self,
        body: str = "",
        format: BodyFormat = BodyFormat.TEXT,
        files: list[StoredFile] | None = None,
        blocks: list[Block] | None = None,
        mentions: list[EntityRef] | None = None,
        internal: bool = False,
        reply_to: CommentPosted | None = None,
        author_name: str = "",
        **fields: Any,
    ) -> CommentPosted:
        """Records a comment on this record and returns it as stamped.

            order.comment("I paid")                       ->  ShopComment(body="I paid", …)
            order.comment(files=[proof])                  a file alone is a comment
            order.comment("Margin is low", internal=True) a note
            order.comment("Thanks", reply_to=earlier)     quotes `earlier`
            order.comment("Urgent", priority="high")      a field of the context's own comment

        1. The record's `comment_event` builds it; a record that names none is refused.
        2. A reply answers a comment of this record; another one is refused.
        3. Its content is checked (`checked`): something said, within the class's limits.
        Final: recorded on the record — stamped with the record, the actor and the flow.
        """
        event = type(self).comment_event
        if event is None:
            raise exceptions.ProgrammingError(
                f"{type(self).__name__} has no discussion: set {type(self).__name__}"
                ".comment_event to the context's comment, a CommentPosted"
            )
        if reply_to is not None and not self.holds(reply_to):
            raise exceptions.InvalidValue(
                "Reply to a comment of this record.", field="reply_to"
            )
        built = event(
            body=body,
            format=format,
            files=list(files or []),
            blocks=list(blocks or []),
            mentions=list(mentions or []),
            internal=internal,
            reply_to=None if reply_to is None else reply_to.quoted(),
            author_name=author_name,
            **fields,
        )
        return cast(CommentPosted, self.record(built.checked()))

    def amend(
        self,
        comment: CommentPosted,
        amendment: Amendment,
        body: str = "",
        format: BodyFormat = BodyFormat.TEXT,
        files: list[StoredFile] | None = None,
        blocks: list[Block] | None = None,
        mentions: list[EntityRef] | None = None,
        emoji: str = "",
    ) -> CommentAmended:
        """Records a change to one of this record's comments and returns it as stamped.

            order.amend(comment, Amendment.EDITED, body="I paid twice")
            order.amend(comment, Amendment.DELETED)
            order.amend(comment, Amendment.REACTED, emoji="👍")

        1. The record's `amendment_event` builds it; a record that names none is append-only.
        2. The comment is one of this record's.
        3. An edit carries its new content, checked as a comment's is; a reaction its emoji.
        Final: recorded on the record, naming the comment.

        Who may make it is the use case's to judge (`EntityDiscussion.may_amend`): the record
        only knows what an amendment is.
        """
        event = type(self).amendment_event
        if event is None:
            raise exceptions.ProgrammingError(
                f"{type(self).__name__}'s comments are append-only: set "
                f"{type(self).__name__}.amendment_event to the context's CommentAmended to "
                "edit, delete, pin or react"
            )
        if not self.holds(comment):
            raise exceptions.AggregateNotFound(
                f"{type(self).__name__} {self.id} has no comment {comment.id}"
            )
        built = event(
            target_id=comment.id,
            amendment=amendment,
            body=body,
            format=format,
            files=list(files or []),
            blocks=list(blocks or []),
            mentions=list(mentions or []),
            emoji=emoji.strip(),
        )
        if amendment is Amendment.EDITED:
            built = built.checked()
        if amendment in (Amendment.REACTED, Amendment.UNREACTED) and not (
            0 < len(built.emoji) <= EMOJI_MAX
        ):
            raise exceptions.InvalidValue("A reaction is one emoji.", field="emoji")
        return cast(CommentAmended, self.record(built))
