"""A record's conversation as use cases, written once and answered by one Feature,
`EntityConversation`.

    class ResponseSalesMessage(MessageAnswer[SalesMessage]): pass
    class ResponseOrderTimeline(ResponseTimeline[SalesMessage, SalesEvent]): pass
    class ResponseSalesRevisions(ResponseRevisions[SalesMessage, SalesMessageEvent]): pass

    class CommandPostOrderMessage(PostMessage[Order, ResponseSalesMessage]): pass
    class CommandEditOrderMessage(EditMessage[Order, ResponseSalesMessage]): pass
    class CommandChangeOrderMessage(ChangeMessage[Order, ResponseSalesMessage]): pass
    class CommandReactToOrderMessage(ReactToMessage[Order, ResponseSalesMessage]): pass
    class QueryOrderTimeline(Timeline[Order, ResponseOrderTimeline]): pass
    class QueryOrderMessageRevisions(MessageRevisions[Order, ResponseSalesRevisions]): pass

    @sales.feature([CommandPostOrderMessage, CommandEditOrderMessage, …])
    class OrderConversation(EntityConversation[Order]):
        def may(self, action, message, dto) -> bool:
            if action in (MessageAction.POST_INTERNAL, MessageAction.READ_INTERNAL):
                return "staff" in (self.context.get("roles") or [])
            return super().may(action, message, dto)

Which classes are read is what the responses name — the message class, and the record's event
class for a timeline that shows its history too: nothing else is declared.

Writing needs reading: the record is read within the caller's reach first. A message is saved
alone — the record is not written, so its version does not move and its `before_save` does not
run.

What a project decides is a method it overrides: who may do what (`may`, one question per
`MessageAction` — the answers are also each message's `viewer_can`), the name a message is signed
with (`actor_display`), the context's own fields of a message (`message_fields`), and how the
files a caller uploaded are taken and given back (`attachments_of`, `discard_attachments`). Each
answer is handed to the use case's service (`conversations.services`): this is the facade, it
decides nothing.

Each DTO base says what its operation is for the record in the contract (`entity_role`): the
timeline a screen draws, the box that posts, the menu that changes a message.
"""

import dataclasses
from enum import StrEnum
from functools import partial
from typing import Any, ClassVar

from pydantic import (
    ConfigDict,
    Field,
    SerializationInfo,
    SerializerFunctionWrapHandler,
    model_serializer,
)

from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.conversations.domain import exceptions
from sincpro_framework.conversations.domain.message import Message, MessageAction
from sincpro_framework.conversations.domain.subscription import (
    Notification,
    NotificationLevel,
)
from sincpro_framework.conversations.services import (
    changing,
    notifying,
    posting,
    reading,
    receiving,
    revisions,
    telling,
    threads,
    timeline,
)
from sincpro_framework.ddd.entity.entity_collection import identity_name
from sincpro_framework.ddd.entity.entity_ref import EntityRef
from sincpro_framework.ddd.field_access import FieldAccess
from sincpro_framework.ddd.metamodel import model_of
from sincpro_framework.ddd.multi_language import MultiLanguage
from sincpro_framework.ddd.reads.reads import EntityReads, declared_by, named_in_type
from sincpro_framework.ddd.stored_file import StoredFile, answer_context
from sincpro_framework.messages.blocks import Block
from sincpro_framework.messages.content import BodyFormat, MessageContent
from sincpro_framework.sincpro_abstractions import DataTransferObject, ReadOnly


class ConversationRole(StrEnum):
    """What a conversation's operation is for its record, in the contract (`x-sincpro-role`)."""

    TIMELINE = "timeline"
    POST_MESSAGE = "post_message"
    EDIT_MESSAGE = "edit_message"
    CHANGE_MESSAGE = "change_message"
    REACT_TO_MESSAGE = "react_to_message"
    MESSAGE_REVISIONS = "message_revisions"
    FOLLOW = "follow"
    MARK_READ = "mark_read"
    RECEIVE_MESSAGE = "receive_message"


ROUTES: dict[ConversationRole, str] = {
    ConversationRole.TIMELINE: "GET /{id}/messages",
    ConversationRole.POST_MESSAGE: "POST /{id}/messages",
    ConversationRole.EDIT_MESSAGE: "PATCH /{id}/messages/{message_id}",
    ConversationRole.CHANGE_MESSAGE: "POST /{id}/messages/{message_id}/{action}",
    ConversationRole.REACT_TO_MESSAGE: "PUT /{id}/messages/{message_id}/reactions/{emoji}",
    ConversationRole.MESSAGE_REVISIONS: "GET /{id}/messages/{message_id}/revisions",
    ConversationRole.FOLLOW: "PUT /{id}/following",
    ConversationRole.MARK_READ: "PUT /{id}/read",
    ConversationRole.RECEIVE_MESSAGE: "POST /{id}/messages/received",
}
"""Where each operation of a record's conversation is served under its resource's base
(`@rest.resource("/orders")`): the messages under the record, a message by its own id beneath
them. `action` is `delete`, `restore`, `redact`, `pin` or `unpin`; `remove` in the body takes a
reaction away; `following: false` stops following."""


class LinkedAnswer(DataTransferObject):
    """An answer that holds messages, and so their files: written with each file's link when a
    gateway that serves files answers it (`linking`, `FileLinks`) — as a record answer is.

    Context: a web library writes an answer with no serialization context, so a file nested in a
    message would lose the link the gateway put around the request; the answer asks for it.
    """

    @model_serializer(mode="wrap")
    def _linked(self, written: SerializerFunctionWrapHandler, info: SerializationInfo) -> Any:
        """Written again with the link maker in play when it was written without one."""
        context = answer_context()
        if info.context is None and context is not None:
            return type(self).__pydantic_serializer__.to_python(
                self, mode=info.mode, context=context
            )
        return written(self)


class MessageAnswer[M](LinkedAnswer):
    """What every write on a message answers: the message as the reader sees it, and what the
    reader may do with it next (`viewer_can`) — the buttons a screen shows."""

    message: M
    viewer_can: list[MessageAction] = Field(default_factory=list)


class TimelineEntry[M, E](DataTransferObject):
    """One entry of a timeline: a message — with what the reader may do with it — or one of the
    record's events."""

    id: str
    message: M | None = None
    event: E | None = None
    viewer_can: list[MessageAction] = Field(default_factory=list)
    replies: int = 0
    """How many replies a message of the main timeline has in its thread."""


class ResponseTimeline[M, E](LinkedAnswer):
    """A page of the timeline, newest first, and the cursor of the page before it — none when
    this is the oldest. `ResponseTimeline[SalesMessage, None]` is a conversation without the
    record's history."""

    entries: list[TimelineEntry[M, E]]
    cursor: str | None = None
    root: M | None = None
    """The message a thread's page is the replies of — none for the main timeline."""
    topic: str = ""
    """What the conversation's changes are told on (`conversation:sales.Order:<id>`)."""
    position: str = ""
    """Where the topic stood before the page was read: a client streaming the topic reads
    `after` its newest entry when a notice says another position."""


class ResponseRevisions[M, E](LinkedAnswer):
    """A message, and what it said each time — its post, then every edit."""

    message: M
    revisions: list[E]


class ResponseFollow[S](DataTransferObject):
    """The caller's subscription to the conversation, as the call left it — none once they
    stopped following it."""

    subscription: S | None = None


class ResponseReadMarker[RM](DataTransferObject):
    """How far the caller read the conversation, as the call left it."""

    marker: RM


class FollowConversation[T, R: DataTransferObject](DataTransferObject):
    """The caller follows the conversation, told what `level` says — every post, only what
    names them, or nothing —, or stops following it with `following=False` (the answer's
    subscription is then none).

    class CommandFollowOrder(FollowConversation[Order, ResponseFollow[Subscription]]): pass
    CommandFollowOrder(id="0192…", level=NotificationLevel.MENTIONS)
    """

    entity_role: ClassVar[ConversationRole] = ConversationRole.FOLLOW

    id: str
    level: NotificationLevel = NotificationLevel.ALL
    following: bool = True


class MarkConversationRead[T, R: DataTransferObject](DataTransferObject):
    """The caller read the record's conversation up to the message `last_read`."""

    entity_role: ClassVar[ConversationRole] = ConversationRole.MARK_READ

    id: str
    last_read: str


def generic_arguments(response: type, origin: type) -> tuple[Any, ...]:
    """The classes `response` gave `origin` — `(SalesMessage, SalesEvent)` for a
    `ResponseTimeline[SalesMessage, SalesEvent]` —, refused when it extends none."""
    for klass in response.__mro__:
        generic = getattr(klass, "__pydantic_generic_metadata__", None) or {}
        if generic.get("origin") is origin and generic.get("args"):
            return tuple(generic["args"])
    raise exceptions.ProgrammingError(
        f"{response.__name__} does not extend {origin.__name__}: "
        f"class {response.__name__}({origin.__name__}[SalesMessage, …])"
    )


def _message_limits(schema: dict[str, Any], dto: type) -> None:
    """The limits of the message class the response names, written into what a post or an
    edit takes — the same the message refuses past (`MessageContent.body_max`, `files_max`,
    `blocks_max`, `mentions_max`), so a client checks them before it sends. Nothing for the
    generic base, which names no message class."""
    named = named_in_type(dto)
    if named is None:
        return
    message_class = generic_arguments(named[1], MessageAnswer)[0]
    if not (isinstance(message_class, type) and issubclass(message_class, MessageContent)):
        return
    fields = schema.get("properties") or {}
    for name, key, limit in (
        ("body", "maxLength", message_class.body_max),
        ("files", "maxItems", message_class.files_max),
        ("blocks", "maxItems", message_class.blocks_max),
        ("mentions", "maxItems", message_class.mentions_max),
    ):
        if name in fields:
            fields[name][key] = limit


class PostMessage[T, R: DataTransferObject](DataTransferObject):
    """A message posted about one record — or an internal note, or a reply.

    CommandPostOrderMessage(id="0192…", body="I paid")
    CommandPostOrderMessage(id="0192…", body="**paid**", format=BodyFormat.MARKDOWN)
    CommandPostOrderMessage(id="0192…", body="Margin is low", internal=True)
    CommandPostOrderMessage(id="0192…", files=["uploads/01a1…"])
    CommandPostOrderMessage(id="0192…", body="Thanks", reply_to="0193…")
    """

    entity_role: ClassVar[ConversationRole] = ConversationRole.POST_MESSAGE
    model_config = ConfigDict(json_schema_extra=_message_limits)

    id: str
    """The record's key (`DEFAULT_GET_ID`)."""
    body: str = ""
    format: BodyFormat = BodyFormat.TEXT
    files: list[str] = Field(default_factory=list)
    """The uploads it carries, as the project's uploads name them — taken by `attachments_of`."""
    blocks: list[Block] = Field(default_factory=list)
    mentions: list[EntityRef] = Field(default_factory=list)
    internal: bool = False
    reply_to: str = ""
    """The id of the message it answers, empty when it answers none."""
    thread_id: str = ""
    """The message it replies under, in a thread — empty for the main timeline."""


class EditMessage[T, R: DataTransferObject](DataTransferObject):
    """A message of the record says something else from now on: a new revision."""

    entity_role: ClassVar[ConversationRole] = ConversationRole.EDIT_MESSAGE
    model_config = ConfigDict(json_schema_extra=_message_limits)

    id: str
    message_id: str
    body: str = ""
    format: BodyFormat = BodyFormat.TEXT
    files: list[str] = Field(default_factory=list)
    """Every file the message carries after the edit: one left out is discarded."""
    blocks: list[Block] = Field(default_factory=list)
    mentions: list[EntityRef] = Field(default_factory=list)


class ChangeMessage[T, R: DataTransferObject](DataTransferObject):
    """A message of the record deleted, restored, redacted, pinned or unpinned.

    CommandChangeOrderMessage(id="0192…", message_id="0193…", action=MessageAction.PIN)
    """

    entity_role: ClassVar[ConversationRole] = ConversationRole.CHANGE_MESSAGE

    id: str
    message_id: str
    action: MessageAction


class ReactToMessage[T, R: DataTransferObject](DataTransferObject):
    """The caller reacts to a message with an emoji — or takes it back with `remove`."""

    entity_role: ClassVar[ConversationRole] = ConversationRole.REACT_TO_MESSAGE

    id: str
    message_id: str
    emoji: str
    remove: bool = False


class ReceiveMessage[T, R: DataTransferObject](DataTransferObject):
    """A message that arrived through a channel — a WhatsApp reply, an email —, said in the
    record's conversation by `author`, the person as the application names them (a contact's
    id). Taken once per `(channel, external_id)`: a provider that calls its webhook again is
    answered the message it already brought.

    CommandReceiveOrderMessage(id="0192…", channel="whatsapp", external_id="wamid.1",
                               author="contact:7", author_display="María", body="¿Ya salió?")
    """

    entity_role: ClassVar[ConversationRole] = ConversationRole.RECEIVE_MESSAGE
    model_config = ConfigDict(json_schema_extra=_message_limits)

    id: str
    """The record's key (`DEFAULT_GET_ID`)."""
    channel: str
    external_id: str
    """The provider's id of the message — what a retried webhook names again."""
    author: str
    author_display: str = ""
    body: str = ""
    format: BodyFormat = BodyFormat.TEXT
    files: list[str] = Field(default_factory=list)
    """What it brought, stored by the project's webhook first and named as its uploads name
    them — taken by `attachments_of`."""
    blocks: list[Block] = Field(default_factory=list)


class Timeline[T, R: DataTransferObject](ReadOnly):
    """A record's messages — and its own events when the response names their class — in one
    page, newest first; the next page is older.

        QueryOrderTimeline(id="0192…")                        the newest fifty
        QueryOrderTimeline(id="0192…", cursor=answer.cursor)  the fifty before
        QueryOrderTimeline(id="0192…", include_events=False)  the messages alone
        QueryOrderTimeline(id="0192…", after=shown[-1].id)    what is new, oldest first
        QueryOrderTimeline(id="0192…", thread_id="0193…")    the replies of one message

    `after` is what a screen that refreshes sends: the newest id it shows. Its answer's
    `cursor` is there when more new ones are left; otherwise the last entry is the next `after`.
    """

    entity_role: ClassVar[ConversationRole] = ConversationRole.TIMELINE

    id: str
    include_events: bool = True
    cursor: str | None = None
    after: str | None = None
    thread_id: str = ""
    """The message whose replies are read — empty for the main timeline, where each message
    says how many replies it has."""

    @classmethod
    def notice_topic(cls, bounded_context: str, key: str) -> str:
        """The topic of the conversation of the record `key` names: what its messages notify,
        and what a stream opened on this read listens to."""
        entity, _ = declared_by(cls)
        return f"conversation:{bounded_context}.{entity.__name__}:{key}"

    limit: int = Field(default=50, ge=1, le=200)


class MessageRevisions[T, R: DataTransferObject](ReadOnly):
    """What one message of the record said each time."""

    entity_role: ClassVar[ConversationRole] = ConversationRole.MESSAGE_REVISIONS

    id: str
    message_id: str


class EntityConversation[T](EntityReads[T]):
    """A record's conversation. Inherit it with the entity, register it with the DTOs it
    answers; every read `EntityReads` answers is answered too."""

    notification_class: ClassVar[type[Notification]] = Notification
    """The notifications a read marker clears — the context's own class when it keeps them
    apart."""

    def viewer(self) -> str:
        """Who is calling: the context's user."""
        return str(self.context.get(ContextKey.USER_ID) or "")

    @classmethod
    def resource_route(cls, dto: type) -> str | None:
        """Where `dto` is served under the resource's base, when it is an operation of the
        conversation (`ROUTES`); a read of the record it extends takes the core's table.

            resource_route(QueryOrderTimeline)   ->  "GET /{id}/messages"
            resource_route(QueryGetOrder)        ->  None
        """
        role = getattr(dto, "entity_role", None)
        return ROUTES.get(role) if isinstance(role, ConversationRole) else None

    def may(self, action: MessageAction, message: Message | None, dto: Any) -> bool:
        """Whether this caller may do `action` — on `message`, or on the conversation when it
        is none (`POST`, `POST_INTERNAL`, `READ_INTERNAL`, `RECEIVE`). Everybody who reads the
        record may do everything but change what another said: editing, deleting, restoring and
        redacting are the author's. Nobody brings a message a channel received (`RECEIVE`): it
        is signed by whoever the call says, so the project grants it to its webhook alone —

            def may(self, action, message, dto) -> bool:
                if action is MessageAction.RECEIVE:
                    return self.viewer() == "whatsapp-webhook"
                return super().may(action, message, dto)
        """
        if action is MessageAction.RECEIVE:
            return False
        if action in (
            MessageAction.EDIT,
            MessageAction.DELETE,
            MessageAction.RESTORE,
            MessageAction.REDACT,
        ):
            return message is not None and message.author == self.viewer()
        return True

    def viewer_can(self, message: Message, dto: Any) -> list[MessageAction]:
        """What the caller may do with `message` as it is now — what `may` allows and its state
        leaves: a deleted message is restored, not edited; a pinned one unpinned."""
        open_ = message.deleted_at is None and message.redacted_at is None
        possible = {
            MessageAction.EDIT: open_,
            MessageAction.DELETE: open_,
            MessageAction.RESTORE: message.deleted_at is not None
            and message.redacted_at is None,
            MessageAction.REDACT: message.redacted_at is None,
            MessageAction.PIN: not message.pinned,
            MessageAction.UNPIN: message.pinned,
            MessageAction.REACT: open_,
        }
        return [
            action
            for action, can in possible.items()
            if can and self.may(action, message, dto)
        ]

    def actor_display(self, dto: Any) -> str:
        """The name a message is signed with — stored as it was then, beside its `author`. Empty
        unless the project names it."""
        return ""

    def attachments_of(self, dto: Any) -> list[StoredFile]:
        """The stored files of the uploads `dto.files` names. A project that takes files
        overrides it with its own uploads — `storage.validate`, then `StoredFile.of` —; without
        it, files sent are refused rather than lost."""
        if dto.files:
            raise exceptions.ProgrammingError(
                f"{type(self).__name__} received files and does not say how its uploads are "
                "taken: override attachments_of(dto) to return their StoredFile"
            )
        return []

    def discard_attachments(self, files: list[StoredFile], dto: Any) -> None:
        """Files no message holds any more: taken for a post that was not stored, left out by an
        edit, erased by a redaction. Nothing, unless the project says otherwise:

            def discard_attachments(self, files, dto) -> None:
                for file in files:
                    self.storage.delete(file.key)
        """

    def message_class(self, dto: Any) -> type[Message]:
        """The message class the response of `dto` names."""
        _, response = declared_by(type(dto))
        origin = (
            ResponseTimeline
            if isinstance(dto, Timeline)
            else ResponseRevisions if isinstance(dto, MessageRevisions) else MessageAnswer
        )
        found = generic_arguments(response, origin)[0]
        if not (isinstance(found, type) and issubclass(found, Message)):
            raise exceptions.ProgrammingError(
                f"{response.__name__} names {found!r}, not a Message class"
            )
        return found

    def message_fields(self, dto: Any) -> dict[str, Any]:
        """The context's own fields of the message, from the call: each field the project added
        to its `PostMessage` that its message class declares too."""
        message_class = self.message_class(dto)
        framework = {one.name for one in dataclasses.fields(Message)}
        own = {
            one.name
            for one in dataclasses.fields(message_class)
            if one.init and one.name not in framework
        }
        added = set(type(dto).model_fields) - set(PostMessage.model_fields)
        return {name: getattr(dto, name) for name in sorted(added & own)}

    def reached(self, dto: Any) -> tuple[type, Any]:
        """The entity `dto` names and its record, read within the caller's reach, always: who
        cannot read a record neither reads nor writes what is said about it, whatever filter
        hides it (a tenant's, a record rule's)."""
        entity, _ = declared_by(type(dto))
        key = dto.id.strip()
        if not key:
            raise exceptions.ProgrammingError(
                f"{type(dto).__name__} needs the {entity.__name__}'s key: a blank one names no "
                "record"
            )
        return entity, self.record_within_reach(entity, key)

    def about_record(
        self, entity: type, record: Any
    ) -> tuple[type, tuple[str, str], tuple[str, str]]:
        """`record` as a conversation names it (`("sales.Order", "0192…")`) and as its events do
        (`("Order", "0192…")`)."""
        identity = str(getattr(record, identity_name(entity)))
        bus = use_context().bus
        bounded_context = bus.label if bus is not None else ""
        return (
            entity,
            (f"{bounded_context}.{entity.__name__}", identity),
            (entity.__name__, identity),
        )

    def about(self, dto: Any) -> tuple[type, tuple[str, str], tuple[str, str]]:
        """The entity `dto` names, and the record it is about as a conversation names it and as
        its events do — the record read within the caller's reach (`reached`)."""
        entity, record = self.reached(dto)
        return self.about_record(entity, record)

    def answered(self, dto: Any, message: Message) -> Any:
        """The response `dto` names, holding `message` as the reader sees it."""
        _, response = declared_by(type(dto))
        return response(message=message.shown(), viewer_can=self.viewer_can(message, dto))

    def message_named(self, dto: Any, subject: tuple[str, str]) -> Message:
        """The message `dto.message_id` names on the record."""
        return changing.stored_message(
            self.reads_from(),
            self.message_class(dto),
            subject[0],
            subject[1],
            dto.message_id,
            self.may(MessageAction.READ_INTERNAL, None, dto),
        )

    def told(self, subject: tuple[str, str]) -> None:
        """The record's conversation told, once its write committed — the topic a screen with
        it open listens to (`conversation:<context>.<Entity>:<id>`)."""
        telling.told_after_commit(
            self.reads_from(),
            use_context().notices(),
            f"conversation:{subject[0]}:{subject[1]}",
        )

    def post_message(self, dto: Any) -> Any:
        """The message saved with its first event; the files it took discarded when it was
        not."""
        _, subject, _ = self.about(dto)
        files = self.attachments_of(dto)
        try:
            message = posting.post(
                self.reads_from(),
                self.message_class(dto),
                subject,
                MessageContent(
                    body=dto.body,
                    format=dto.format,
                    files=files,
                    blocks=list(dto.blocks),
                    mentions=list(dto.mentions),
                ),
                dto.internal,
                dto.reply_to,
                dto.thread_id,
                (self.viewer(), self.actor_display(dto)),
                self.message_fields(dto),
                lambda action, message: self.may(action, message, dto),
            )
        except Exception:
            self.discard_attachments(files, dto)
            raise
        self.told(subject)
        return self.answered(dto, message)

    def edit_message(self, dto: Any) -> Any:
        """A new revision of the message; the files the edit left out discarded once saved."""
        _, subject, _ = self.about(dto)
        message = self.message_named(dto, subject)
        files = self.attachments_of(dto)
        try:
            dropped = changing.edit(
                self.reads_from(),
                message,
                MessageContent(
                    body=dto.body,
                    format=dto.format,
                    files=files,
                    blocks=list(dto.blocks),
                    mentions=list(dto.mentions),
                ),
                partial(self.may, dto=dto),
            )
        except Exception:
            kept = {one.key for one in message.files}
            self.discard_attachments([one for one in files if one.key not in kept], dto)
            raise
        self.discard_attachments(dropped, dto)
        self.told(subject)
        return self.answered(dto, message)

    def change_message(self, dto: Any) -> Any:
        """The message deleted, restored, redacted, pinned or unpinned; what a redaction erased
        discarded."""
        _, subject, _ = self.about(dto)
        message = self.message_named(dto, subject)
        erased = changing.change(
            self.reads_from(), message, dto.action, partial(self.may, dto=dto)
        )
        self.discard_attachments(erased, dto)
        self.told(subject)
        return self.answered(dto, message)

    def react_to_message(self, dto: Any) -> Any:
        """The caller's reaction added or taken back — over what the message holds now when
        somebody else reacted at the same time."""
        _, subject, _ = self.about(dto)
        message = changing.react(
            self.reads_from(),
            self.message_named(dto, subject),
            dto.emoji,
            self.viewer(),
            dto.remove,
            partial(self.may, dto=dto),
            partial(self.message_named, dto, subject),
        )
        self.told(subject)
        return self.answered(dto, message)

    def timeline(self, dto: Any) -> Any:
        """A page of the record's messages — and of its events, when the response names their
        class and the call wants them —, newest first: the main timeline, each message with how
        many replies it has, or the replies of the thread `thread_id` names, with its root."""
        entity, subject, record = self.about(dto)
        _, response = declared_by(type(dto))
        message_class, events_class = generic_arguments(response, ResponseTimeline)
        reads_internal = self.may(MessageAction.READ_INTERNAL, None, dto)
        root = (
            changing.stored_message(
                self.reads_from(),
                message_class,
                subject[0],
                subject[1],
                dto.thread_id,
                reads_internal,
            )
            if dto.thread_id
            else None
        )
        events = (
            events_class
            if dto.include_events
            and isinstance(events_class, type)
            and events_class is not type(None)
            else None
        )
        topic = f"conversation:{subject[0]}:{subject[1]}"
        position = use_context().notices().positions([topic])[0].position
        entries, cursor = timeline.page(
            self.reads_from(),
            message_class,
            events,
            subject,
            record,
            reads_internal,
            dto.cursor,
            dto.limit,
            FieldAccess.current().unreadable(entity),
            model_of(entity).presented.display,
            dto.after,
            dto.thread_id,
        )
        replies = (
            {}
            if root is not None
            else threads.replies(
                self.reads_from(),
                message_class,
                subject,
                [one.id for one in entries if isinstance(one, Message)],
                reads_internal,
            )
        )
        return response(
            entries=[
                (
                    {
                        "id": one.id,
                        "message": one,
                        "viewer_can": self.viewer_can(one, dto),
                        "replies": replies.get(one.id, 0),
                    }
                    if isinstance(one, Message)
                    else {"id": one.id, "event": one}
                )
                for one in entries
            ],
            cursor=cursor,
            root=None if root is None else root.shown(),
            topic=topic,
            position=position,
        )

    def receive_message(self, dto: Any) -> Any:
        """A message a channel brought, taken once; the files it brought discarded when it was
        not stored — or, brought before, the ones the stored message does not hold."""
        _, subject, _ = self.about(dto)
        if not self.may(MessageAction.RECEIVE, None, dto):
            raise exceptions.MessageRefused(
                str(
                    MultiLanguage(
                        "You may not bring messages into this conversation.",
                        es="No puedes traer mensajes a esta conversación.",
                    )
                )
            )
        files = self.attachments_of(dto)
        try:
            message, now = receiving.receive(
                self.reads_from(),
                self.message_class(dto),
                subject,
                dto.channel,
                dto.external_id,
                (dto.author, dto.author_display),
                MessageContent(
                    body=dto.body, format=dto.format, files=files, blocks=list(dto.blocks)
                ),
                self.message_fields(dto),
            )
        except Exception:
            self.discard_attachments(files, dto)
            raise
        if not now:
            kept = {one.key for one in message.files}
            self.discard_attachments([one for one in files if one.key not in kept], dto)
            return self.answered(dto, message)
        self.told(subject)
        return self.answered(dto, message)

    def message_revisions(self, dto: Any) -> Any:
        """The message and what it said each time."""
        _, subject, _ = self.about(dto)
        _, response = declared_by(type(dto))
        _, events_class = generic_arguments(response, ResponseRevisions)
        message = self.message_named(dto, subject)
        return response(
            message=message.shown(),
            revisions=revisions.revisions(self.reads_from(), message, events_class),
        )

    def follow(self, dto: Any) -> Any:
        """The caller follows the conversation at a level, or stops following it."""
        _, subject, _ = self.about(dto)
        _, response = declared_by(type(dto))
        subscription_class = generic_arguments(response, ResponseFollow)[0]
        subscription = notifying.follow(
            self.reads_from(),
            subscription_class,
            subject,
            self.viewer(),
            dto.level,
            dto.following,
        )
        return response(subscription=subscription)

    def mark_read(self, dto: Any) -> Any:
        """The caller read the conversation up to `last_read` — a marker never moves back —, and
        their notifications of it up to there."""
        _, subject, _ = self.about(dto)
        _, response = declared_by(type(dto))
        marker_class = generic_arguments(response, ResponseReadMarker)[0]
        marker = reading.mark_read(
            self.reads_from(),
            marker_class,
            type(self).notification_class,
            subject,
            self.viewer(),
            dto.last_read,
        )
        return response(marker=marker)

    def execute(self, dto: Any) -> Any:
        """Each conversation DTO to its use case; every other DTO is a read `EntityReads`
        answers — or, listed after this on one Feature, an edit `EntityEdits` answers."""
        match dto:
            case PostMessage():
                return self.post_message(dto)
            case EditMessage():
                return self.edit_message(dto)
            case ChangeMessage():
                return self.change_message(dto)
            case ReactToMessage():
                return self.react_to_message(dto)
            case Timeline():
                return self.timeline(dto)
            case MessageRevisions():
                return self.message_revisions(dto)
            case FollowConversation():
                return self.follow(dto)
            case MarkConversationRead():
                return self.mark_read(dto)
            case ReceiveMessage():
                return self.receive_message(dto)
        return super().execute(dto)
