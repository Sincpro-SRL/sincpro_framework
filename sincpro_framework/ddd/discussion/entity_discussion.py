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
with (`author_name`), and how the files a caller uploaded are taken (`files_of`).
"""

import dataclasses
from typing import Any

from pydantic import Field

from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.ddd import exceptions
from sincpro_framework.ddd.criteria import (
    All,
    Condition,
    Criteria,
    Expression,
    Not,
    Operator,
    Sort,
)
from sincpro_framework.ddd.discussion.comment import (
    AUTHORED,
    Amendment,
    CommentAmended,
    CommentPosted,
    wire_names,
)
from sincpro_framework.ddd.discussion.discussion_mixin import DiscussionMixin
from sincpro_framework.ddd.entity.entity_ref import EntityRef
from sincpro_framework.ddd.field_access import FieldAccess
from sincpro_framework.ddd.messages.blocks import Block
from sincpro_framework.ddd.messages.content import BodyFormat
from sincpro_framework.ddd.metamodel import model_of
from sincpro_framework.ddd.query import Query, ResponsePaginatedQuery
from sincpro_framework.ddd.reads.reads import (
    EntityReads,
    declared_by,
    events_of,
    subject,
    told,
)
from sincpro_framework.ddd.stored_file import StoredFile
from sincpro_framework.sincpro_abstractions import DataTransferObject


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

    A caller's criteria narrows it — only comments (`name`), a period (`created_at`) — and its
    order and page replace the default; it never leaves the record.
    """

    id: str
    """The record's key (`DEFAULT_GET_ID`)."""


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
        """Whether this caller may make `amendment` to `comment`: what changes what it says —
        an edit, a deletion, a restoration — is its author's; a pin and a reaction are
        anybody's who reads it. A call with no user, or a comment nobody signed, is not
        refused."""
        if amendment not in AUTHORED:
            return True
        user = use_context().get(ContextKey.USER_ID)
        return not user or comment.actor is None or comment.actor == user

    def author_name(self, dto: Any) -> str:
        """The name a comment is signed with — kept as it was then, beside its `actor`. Empty
        unless the project names it."""
        return ""

    def files_of(self, dto: Any) -> list[StoredFile]:
        """The stored files of the uploads `dto.files` names. A project that takes files
        overrides it with its own uploads — `storage.validate`, then `StoredFile.of` — since
        what an upload id means is its own."""
        if dto.files:
            raise exceptions.ProgrammingError(
                f"{type(self).__name__} received files and does not say how its uploads are "
                "taken: override files_of(dto) to return their StoredFile"
            )
        return []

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

    def discussed_record(self, dto: Any) -> tuple[type, type, Any]:
        """The entity, the response, and the record `dto.id` names within the caller's reach —
        who cannot read a record cannot write on it.

            discussed_record(CommandCommentOrder(id="0192…"))  ->  (Order, Response…, order)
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
        return entity, response, self.previewed(entity, key)

    def answered(self, response: type, comment: CommentPosted, dto: Any) -> Any:
        """`response` holding `comment`, refused when it has no `comment` field."""
        if "comment" not in getattr(response, "model_fields", {}):
            raise exceptions.ProgrammingError(
                f"{type(dto).__name__} answers {getattr(response, '__name__', response)!r}, "
                "which does not hold the comment: class ResponseShopComment"
                "(DataTransferObject): comment: ShopComment"
            )
        return response(comment=comment)

    def comment_of(
        self, entity: type, record: Any, comment_id: str, dto: Any
    ) -> tuple[CommentPosted, list[CommentAmended]]:
        """One comment of `record`, as stored, and its amendments — the same miss as a missing
        record when it is another record's, or a note this caller does not read.

            comment_of(Order, order, "0193…", dto)   ->  (ShopComment(…), [ShopCommentAmended(…)])
            comment_of(Order, order, "nope", dto)    ->  raises AggregateNotFound
        """
        event = entity.comment_event
        found = (
            self.reads_from().get(event, comment_id.strip()) if comment_id.strip() else None
        )
        if (
            not isinstance(found, CommentPosted)
            or not record.holds(found)
            or (found.internal and not self.reads_internal(dto))
        ):
            raise exceptions.AggregateNotFound(
                f"{entity.__name__} has no comment {comment_id}"
            )
        amendments: list[CommentAmended] = []
        if entity.amendment_event is not None:
            amendments = list(
                self.reads_from()
                .fetch_all(
                    entity.amendment_event,
                    Criteria(
                        selection=Condition(field="target_id", value=found.id),
                        order=Sort.parse("id"),
                    ),
                )
                .items
            )
        return found, amendments

    def notes_left_out(self, events: type, dto: Any) -> Not | None:
        """The filter that leaves the notes out of a read of `events`, for a caller who does not
        read them (`reads_internal`); none for one who does, or when no comment is under
        `events`.

            reads_internal False   ->  Not(All([name IN ("shop.v1.comment",), internal == True]))
            reads_internal True    ->  None

        A fact holds no `internal`: `name IN` is false for it, so the `Not` keeps it on every
        engine.
        """
        comment_names = wire_names(CommentPosted, events)
        if not comment_names or self.reads_internal(dto):
            return None
        return Not(
            negate=All(
                all=[
                    Condition(field="name", operator=Operator.IN, value=comment_names),
                    Condition(field="internal", value=True),
                ]
            )
        )

    def post_comment(self, dto: Any) -> Any:
        """The comment stored on the record, the record itself left as it was.

        1. The entity holds a discussion; the record is read within the caller's reach.
        2. A note only from who writes notes (`writes_internal`), else `CommentRefused`.
        3. A reply answers a comment of this record the caller reads.
        4. The files taken (`files_of`), the author named (`author_name`); the record posts it
           (`comment`) — its content checked there.
        Final: the comment saved alone, answered as `comment`.
        """
        entity, response, record = self.discussed_record(dto)
        if dto.internal and not self.writes_internal(dto):
            raise exceptions.CommentRefused("You may not write internal notes here.")
        parent = None
        if dto.reply_to.strip():
            parent, amendments = self.comment_of(entity, record, dto.reply_to, dto)
            parent = parent.amended(amendments)
        posted = record.comment(
            body=dto.body,
            format=dto.format,
            files=self.files_of(dto),
            blocks=list(dto.blocks),
            mentions=list(dto.mentions),
            internal=dto.internal,
            reply_to=parent,
            author_name=self.author_name(dto),
        )
        self.reads_from().save(posted)
        return self.answered(response, posted, dto)

    def amend_comment(self, dto: Any) -> Any:
        """The change stored, and the comment answered as it left it.

        1. The entity holds a discussion; the record is read within the caller's reach.
        2. The comment is one of its comments the caller reads, folded with its amendments.
        3. The caller may make this change (`may_amend`), else `CommentRefused`.
        4. The record amends it (`amend`) — an edit's content checked there.
        Final: the amendment saved alone; the comment answered with every amendment applied.
        """
        entity, response, record = self.discussed_record(dto)
        stored, amendments = self.comment_of(entity, record, dto.comment_id, dto)
        current = stored.amended(amendments)
        if not self.may_amend(current, dto.amendment, dto):
            raise exceptions.CommentRefused(f"You may not {dto.amendment} this comment.")
        edited = dto.amendment is Amendment.EDITED
        amendment = record.amend(
            current,
            dto.amendment,
            body=dto.body,
            format=dto.format,
            files=self.files_of(dto) if edited else [],
            blocks=list(dto.blocks) if edited else [],
            mentions=list(dto.mentions) if edited else [],
            emoji=dto.emoji,
        )
        self.reads_from().save(amendment)
        return self.answered(response, stored.amended([*amendments, amendment]), dto)

    def domain_events(self, dto: Any) -> Any:
        """The record's history as `EntityReads` answers it — every fact, every comment as it
        was written and every amendment, oldest first: what an audit reads — without the notes
        for a caller who does not read them (`notes_left_out`)."""
        _, response = declared_by(type(dto))
        notes = self.notes_left_out(events_of(response), dto)
        if notes is None:
            return super().domain_events(dto)
        criteria = dto.criteria.model_copy(
            update=(
                {"selection": All(all=[dto.criteria.selection, notes])}
                if dto.criteria.selection is not None
                else {"selection": notes}
            )
        )
        return super().domain_events(dto.model_copy(update={"criteria": criteria}))

    def timeline(self, dto: Any) -> Any:
        """The record's facts and comments, newest first, a page at a time.

        1. The events are read where the response holds them (`events: list[ShopEvent]`); the
           identity they name is the record's (`history_identity`), read within reach.
        2. Never an amendment, and no note for who does not read notes (`notes_left_out`) —
           both by the wire names of the context's classes (`wire_names`), so a fact, whose
           `internal` is empty, is always there. The caller's criteria is laid over it — its
           filter adds, its order and page replace.
        3. The amendments of the comments on the page, in one read, folded onto each.
        Final: each entry as the caller is told it (`told`), answered as the response declares.
        """
        entity, response = self.discussed(dto)
        events = events_of(response)
        identity = self.history_identity(entity, dto.id.strip(), dto)
        parts: list[Expression] = [subject(entity.__name__, identity)]
        amendment_names = wire_names(CommentAmended, events)
        if amendment_names:
            parts.append(
                Not(
                    negate=Condition(
                        field="name", operator=Operator.IN, value=amendment_names
                    )
                )
            )
        notes = self.notes_left_out(events, dto)
        if notes is not None:
            parts.append(notes)
        where = All(all=parts)
        criteria = Criteria(selection=where, order=Sort.parse("-id")).replaced_by(
            dto.criteria
        )
        page = self.reads_from().search(events, criteria)
        shown = [one.id for one in page.items if isinstance(one, CommentPosted)]
        by_comment: dict[str, list[CommentAmended]] = {}
        if shown:
            amendments = self.reads_from().fetch_all(
                events,
                Criteria(
                    selection=Condition(field="target_id", operator=Operator.IN, value=shown),
                    order=Sort.parse("id"),
                ),
            )
            for one in amendments.items:
                by_comment.setdefault(one.target_id, []).append(one)
        unreadable = FieldAccess.current().unreadable(entity)
        display = model_of(entity).presented.display
        entries = tuple(
            told(
                (
                    one.amended(by_comment.get(one.id, []))
                    if isinstance(one, CommentPosted)
                    else one
                ),
                unreadable,
                display,
            )
            for one in page.items
        )
        return response.of(dataclasses.replace(page, items=entries), criteria)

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
