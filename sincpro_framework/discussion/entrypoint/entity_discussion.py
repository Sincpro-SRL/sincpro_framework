"""A record's discussion as use cases, written once: `PostComment`, `AmendComment` and `Timeline`,
answered by one Feature, `EntityDiscussion`.

    class ResponseShopComment(DataTransferObject):
        comment: ShopComment

    class ResponseOrderTimeline(ResponsePaginatedQuery):
        events: list[ShopEvent]

    class CommandCommentOrder(PostComment[Order, ResponseShopComment]): pass
    class CommandAmendOrderComment(AmendComment[Order, ResponseShopComment]): pass
    class QueryOrderTimeline(Timeline[Order, ResponseOrderTimeline]): pass

    @shop.feature([CommandCommentOrder, CommandAmendOrderComment, QueryOrderTimeline])
    class OrderDiscussion(EntityDiscussion[Order]):
        def reads_internal(self, dto) -> bool:
            return "staff" in (self.context.get("roles") or [])     # notes for the staff alone

The timeline is the record's history and its discussion in one page, newest first: its facts,
its comments as their amendments left them, never an amendment on its own. A page is one read of
the event table's record index, and one more for the amendments of the comments on it — the same
cost at the first page and at the thousandth. The cursor of an answer, sent back, is the page
before it.

Writing needs reading: the record is read within the caller's reach first, and a comment is
saved alone — the record is not written, so its version does not move and its `before_save`
does not run.

What a project decides is a method it overrides: who reads notes (`reads_internal`), who writes
them (`writes_internal`), who may change a comment (`may_amend`), the name a comment is signed
with (`author_name`), the context's own fields of a comment (`comment_fields`), and how the files
a caller uploaded are taken (`files_of`). Each answer is
handed to the use case's service (`discussion.services`): this is the facade, it decides nothing.

Each DTO base says what its operation is for the record in the contract (`entity_role`): the
timeline a screen draws, the box that posts, the menu that amends.
"""

import dataclasses
from enum import StrEnum
from functools import partial
from typing import Any, ClassVar

from pydantic import Field

from sincpro_framework.ddd.criteria import All
from sincpro_framework.ddd.entity.entity_ref import EntityRef
from sincpro_framework.ddd.query import Query, ResponsePaginatedQuery
from sincpro_framework.ddd.reads.reads import EntityReads, declared_by, events_of
from sincpro_framework.ddd.stored_file import StoredFile
from sincpro_framework.discussion.domain import exceptions
from sincpro_framework.discussion.domain.comment import Amendment, CommentPosted
from sincpro_framework.discussion.domain.discussion_mixin import DiscussionMixin
from sincpro_framework.discussion.services import amending, posting
from sincpro_framework.discussion.services.timeline import notes_left_out, timeline_page
from sincpro_framework.messages.blocks import Block
from sincpro_framework.messages.content import BodyFormat, MessageContent
from sincpro_framework.sincpro_abstractions import DataTransferObject


class DiscussionRole(StrEnum):
    """What a discussion's operation is for its record, in the contract (`x-sincpro-role`)."""

    TIMELINE = "timeline"
    POST_COMMENT = "post_comment"
    AMEND_COMMENT = "amend_comment"


class PostComment[T, R: DataTransferObject](DataTransferObject):
    """A comment posted on one record — or a note, or a reply.

        class CommandCommentOrder(PostComment[Order, ResponseShopComment]):
            pass

        CommandCommentOrder(id="0192…", body="I paid")
        CommandCommentOrder(id="0192…", body="**paid**", format=BodyFormat.MARKDOWN)
        CommandCommentOrder(id="0192…", body="Margin is low", internal=True)
        CommandCommentOrder(id="0192…", files=["uploads/01a1…"])
        CommandCommentOrder(id="0192…", body="Thanks", reply_to="0193…")

    The response holds the comment as stored: `comment: ShopComment`.
    """

    entity_role: ClassVar[DiscussionRole] = DiscussionRole.POST_COMMENT

    id: str
    """The record's key (`DEFAULT_GET_ID`)."""
    body: str = ""
    format: BodyFormat = BodyFormat.TEXT
    files: list[str] = Field(default_factory=list)
    """The uploads it carries, as the project's uploads name them — taken by `files_of`."""
    blocks: list[Block] = Field(default_factory=list)
    mentions: list[EntityRef] = Field(default_factory=list)
    internal: bool = False
    """A note."""
    reply_to: str = ""
    """The id of the comment it answers, empty when it answers none."""


class AmendComment[T, R: DataTransferObject](DataTransferObject):
    """A change to one comment of a record: edit it, delete or restore it, pin or unpin it, react
    to it or take the reaction back.

        class CommandAmendOrderComment(AmendComment[Order, ResponseShopComment]):
            pass

        CommandAmendOrderComment(id="0192…", comment_id="0193…", amendment=Amendment.EDITED,
                                 body="I paid twice")
        CommandAmendOrderComment(id="0192…", comment_id="0193…", amendment=Amendment.DELETED)
        CommandAmendOrderComment(id="0192…", comment_id="0193…",
                                 amendment=Amendment.REACTED, emoji="👍")

    The response holds the comment as the change left it: `comment: ShopComment`.
    """

    entity_role: ClassVar[DiscussionRole] = DiscussionRole.AMEND_COMMENT

    id: str
    """The record's key (`DEFAULT_GET_ID`)."""
    comment_id: str
    amendment: Amendment
    body: str = ""
    """An edit's new text — like `format`, `files`, `blocks` and `mentions`, read for an edit
    only."""
    format: BodyFormat = BodyFormat.TEXT
    files: list[str] = Field(default_factory=list)
    blocks: list[Block] = Field(default_factory=list)
    mentions: list[EntityRef] = Field(default_factory=list)
    emoji: str = ""
    """A reaction's emoji."""


class Timeline[T, R: ResponsePaginatedQuery](Query):
    """A record's facts and comments in one page, newest first; the next page is older.

        class QueryOrderTimeline(Timeline[Order, ResponseOrderTimeline]):
            pass

        QueryOrderTimeline(id="0192…")                                   the newest fifty
        QueryOrderTimeline(id="0192…", criteria=Criteria(pagination=Pagination(
            limit=50, strategy=Cursor(token=answer.cursor))))                the fifty before

        QueryOrderTimeline(id="0192…", facts=False)                      the comments alone

    A caller's criteria narrows it — a period (`created_at`), one author (`actor`) — and its
    order and page replace the default; it never leaves the record.
    """

    entity_role: ClassVar[DiscussionRole] = DiscussionRole.TIMELINE

    id: str
    """The record's key (`DEFAULT_GET_ID`)."""
    facts: bool = True
    """With the record's facts; `False`: its comments alone — a conversation that draws the
    history apart, still a page of the size asked."""


class EntityDiscussion[T](EntityReads[T]):
    """A record's discussion. Inherit it with the entity, register it with the DTOs it answers;
    every read `EntityReads` answers is answered too.

    Next to `EntityEdits` on one Feature, list it first —
    `class OrderFeature(EntityDiscussion[Order], EntityEdits[Order])` — and each answers its own.
    """

    def reads_internal(self, dto: Any) -> bool:
        """Whether this caller reads notes. Everybody who reads the record, unless the project
        says otherwise."""
        return True

    def writes_internal(self, dto: Any) -> bool:
        """Whether this caller writes notes. Everybody who reads the record, unless the project
        says otherwise."""
        return True

    def may_amend(self, comment: CommentPosted, amendment: Amendment, dto: Any) -> bool:
        """Whether this caller may make `amendment` to `comment`. Anybody who reads it, unless
        the project says otherwise — a project where only the author changes what a comment
        says overrides it:

            def may_amend(self, comment, amendment, dto) -> bool:
                if amendment in (Amendment.REACTED, Amendment.UNREACTED, Amendment.PINNED,
                                 Amendment.UNPINNED):
                    return True
                return comment.actor == self.context.get(ContextKey.USER_ID)
        """
        return True

    def author_name(self, dto: Any) -> str:
        """The name a comment is signed with — stored as it was then, beside its `actor`. Empty
        unless the project names it."""
        return ""

    def files_of(self, dto: Any) -> list[StoredFile]:
        """The stored files of the uploads `dto.files` names. A project that takes files
        overrides it with its own uploads — `storage.validate`, then `StoredFile.of` — since
        what an upload id means is its own; without it, files sent are refused rather than
        lost."""
        if dto.files:
            raise exceptions.ProgrammingError(
                f"{type(self).__name__} received files and does not say how its uploads are "
                "taken: override files_of(dto) to return their StoredFile"
            )
        return []

    def discard_files(self, files: list[StoredFile], dto: Any) -> None:
        """The files `files_of` took for a comment or an edit that was then not stored — a note
        refused, a message that says too much, a save that failed. Nothing, unless the project
        says otherwise; a project that stores uploads in `files_of` removes them here:

            def discard_files(self, files, dto) -> None:
                for file in files:
                    for key in file.keys:
                        self.storage.delete(key)
        """

    def discussed(self, dto: Any) -> tuple[type, type]:
        """The entity and the response `dto` names, the entity refused when it holds no
        discussion."""
        entity, response = declared_by(type(dto))
        if not (
            isinstance(entity, type)
            and issubclass(entity, DiscussionMixin)
            and entity.comment_event is not None
        ):
            raise exceptions.ProgrammingError(
                f"{type(dto).__name__} names {entity.__name__}, which holds no discussion: "
                f"class {entity.__name__}(DiscussionMixin, Entity) with its comment_event"
            )
        return entity, response

    def comment_fields(self, dto: Any) -> dict[str, Any]:
        """The context's own fields of the comment, from the call: each field the project added
        to its `PostComment` that its comment class declares too.

            class ShopComment(CommentPosted, ShopEvent):
                priority: str = ""

            class CommandCommentOrder(PostComment[Order, ResponseShopComment]):
                priority: str = ""

            CommandCommentOrder(id="0192…", body="Urgent", priority="high")
            ->  ShopComment(body="Urgent", priority="high", …)

        Only the context's own fields its constructor takes: one of `CommentPosted`'s
        (`author_name`, …) has its own source — `author_name(dto)`, the record, the content —,
        and a field built after construction (`init=False`) is the event's. A project fills them
        its own way — from the context, from the record — by overriding it.
        """
        entity, _ = self.discussed(dto)
        framework = {field.name for field in dataclasses.fields(CommentPosted)}
        own = {
            field.name
            for field in dataclasses.fields(entity.comment_event)
            if field.init and field.name not in framework
        }
        added = set(type(dto).model_fields) - set(PostComment.model_fields)
        return {name: getattr(dto, name) for name in sorted(added & own)}

    def discussed_record(self, dto: Any) -> tuple[type, Any]:
        """The response, and the record `dto.id` names within the caller's reach — who cannot
        read a record cannot write on it.

            discussed_record(CommandCommentOrder(id="0192…"))  ->  (Response…, order)
            discussed_record(CommandCommentOrder(id=" "))      ->  raises ProgrammingError
            discussed_record(CommandCommentOrder(id="nope"))   ->  raises AggregateNotFound
        """
        entity, response = self.discussed(dto)
        key = dto.id.strip()
        if not key:
            raise exceptions.ProgrammingError(
                f"{type(dto).__name__} needs the {entity.__name__}'s key: a blank one names no "
                "record"
            )
        return response, self.previewed(entity, key)

    def answered(self, response: type, comment: CommentPosted, dto: Any) -> Any:
        """`response` holding `comment`, refused when it has no `comment` field."""
        if "comment" not in getattr(response, "model_fields", {}):
            raise exceptions.ProgrammingError(
                f"{type(dto).__name__} answers {getattr(response, '__name__', response)!r}, "
                "which does not hold the comment: class ResponseShopComment"
                "(DataTransferObject): comment: ShopComment"
            )
        return response(comment=comment)

    def post_comment(self, dto: Any) -> Any:
        """The comment stored on the record, the record left as it was (`posting.post`); the
        files it took discarded (`discard_files`) when it is not stored."""
        response, record = self.discussed_record(dto)
        files = self.files_of(dto)
        try:
            content = MessageContent(
                body=dto.body,
                format=dto.format,
                files=files,
                blocks=list(dto.blocks),
                mentions=list(dto.mentions),
            )
            posted = posting.post(
                self.reads_from(),
                record,
                content,
                dto.internal,
                dto.reply_to,
                self.author_name(dto),
                self.reads_internal(dto),
                self.writes_internal(dto),
                self.comment_fields(dto),
            )
        except Exception:
            if files:
                self.discard_files(files, dto)
            raise
        return self.answered(response, posted, dto)

    def amend_comment(self, dto: Any) -> Any:
        """The change stored, and the comment answered as it left it (`amending.amend`); an
        edit's files taken, no other change's — and discarded when the change is not stored.
        """
        response, record = self.discussed_record(dto)
        files = self.files_of(dto) if dto.amendment is Amendment.EDITED else []
        try:
            content = MessageContent(
                body=dto.body,
                format=dto.format,
                files=files,
                blocks=list(dto.blocks),
                mentions=list(dto.mentions),
            )
            amended = amending.amend(
                self.reads_from(),
                record,
                dto.comment_id,
                dto.amendment,
                content,
                dto.emoji,
                self.reads_internal(dto),
                partial(self.may_amend, dto=dto),
            )
        except Exception:
            if files:
                self.discard_files(files, dto)
            raise
        return self.answered(response, amended, dto)

    def domain_events(self, dto: Any) -> Any:
        """The record's history as `EntityReads` answers it — every fact, every comment as it
        was written and every amendment, oldest first: what an audit reads — without the notes
        for a caller who does not read them (`notes_left_out`)."""
        _, response = declared_by(type(dto))
        notes = None if self.reads_internal(dto) else notes_left_out(events_of(response))
        if notes is None:
            return super().domain_events(dto)
        selection = dto.criteria.selection
        criteria = dto.criteria.model_copy(
            update={"selection": notes if selection is None else All(all=[selection, notes])}
        )
        return super().domain_events(dto.model_copy(update={"criteria": criteria}))

    def timeline(self, dto: Any) -> Any:
        """A page of the record's facts and comments, newest first (`timeline_page`), read by
        the identity its events name (`history_identity`) — the notes left out for a caller
        who does not read them."""
        entity, response = self.discussed(dto)
        events = events_of(response)
        identity = self.history_identity(entity, dto.id.strip(), dto)
        notes = None if self.reads_internal(dto) else notes_left_out(events)
        page, criteria = timeline_page(
            self.reads_from(), entity, identity, events, notes, dto.criteria, dto.facts
        )
        return response.of(page, criteria)

    def execute(self, dto: Any) -> Any:
        """A `PostComment` is posted, an `AmendComment` applied and a `Timeline` read; every
        other DTO is a read `EntityReads` answers — or, listed after this on one Feature, an
        edit `EntityEdits` answers."""
        match dto:
            case PostComment():
                return self.post_comment(dto)
            case AmendComment():
                return self.amend_comment(dto)
            case Timeline():
                return self.timeline(dto)
        return super().execute(dto)
