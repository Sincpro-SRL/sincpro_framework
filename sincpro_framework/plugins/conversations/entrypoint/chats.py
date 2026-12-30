"""Chats as use cases: a direct message, a private group, an open channel — opened, joined, left,
renamed, archived, listed —, and the conversation of each, the same one a record has, read and
written by its members.

    class ResponseChat(ChatAnswer[Chat]): pass
    class CommandOpenChat(OpenChat[Chat, ResponseChat]): pass
    class CommandOpenDirectChat(OpenDirectChat[Chat, ResponseChat]): pass
    class CommandChangeChatMembers(ChangeChatMembers[Chat, ResponseChat]): pass
    class CommandEditChat(EditChat[Chat, ResponseChat]): pass
    class ResponseMyChats(ResponseChats[Chat, ConversationSummary]): pass
    class QueryMyChats(ChatList[Chat, ResponseMyChats]): pass

    @chat.feature([CommandOpenChat, CommandOpenDirectChat, CommandChangeChatMembers,
                   CommandEditChat, QueryMyChats])
    @rest.resource("/chats")
    class Chats(ChatDirectory[Chat]): pass

    class CommandPostChatMessage(PostMessage[Chat, ResponseChatMessage]): pass
    class QueryChatTimeline(Timeline[Chat, ResponseChatTimeline]): pass
    …
    @chat.feature([CommandPostChatMessage, QueryChatTimeline, …])
    @rest.resource("/chats")
    class ChatMessages(ChatConversation[Chat]): pass

Over REST, both under one base: `POST /chats`, `POST /chats/direct`, `GET /chats/mine` (the
caller's chats by activity), `PATCH /chats/{id}`, `PATCH /chats/{id}/members` — a `Search` of
the chat entity at `GET /chats`, within what the caller sees —, and the conversation's own routes —
`GET /chats/{id}/messages`, `POST /chats/{id}/messages`, ….

One permission question each: `ChatDirectory.may(action, chat, dto)` for what is done to a chat,
`ChatConversation.may(action, message, dto)` for what is said in it — both from membership,
both the project's to override.
"""

from contextvars import ContextVar
from enum import StrEnum
from typing import Any, ClassVar

from pydantic import Field

from sincpro_framework.common.scoping import ScopedValue
from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.ddd.multi_language import MultiLanguage
from sincpro_framework.ddd.reads.reads import EntityReads, declared_by
from sincpro_framework.ddd.repositories.data_filters import DataFilters
from sincpro_framework.plugins.conversations.domain import exceptions
from sincpro_framework.plugins.conversations.domain.chat import Chat, ChatAction, ChatKind
from sincpro_framework.plugins.conversations.domain.message import Message, MessageAction
from sincpro_framework.plugins.conversations.domain.subscription import (
    Notification,
    NotificationLevel,
    ReadMarker,
    Subscription,
)
from sincpro_framework.plugins.conversations.domain.summary import ConversationSummary
from sincpro_framework.plugins.conversations.entrypoint.entity_conversation import (
    ChangeMessage,
    EditMessage,
    EntityConversation,
    FollowConversation,
    MarkConversationRead,
    MessageRevisions,
    PostMessage,
    ReactToMessage,
    ReceiveMessage,
    Timeline,
)
from sincpro_framework.plugins.conversations.services import chats, telling
from sincpro_framework.sincpro_abstractions import DataTransferObject, ReadOnly


class ChatAnswer[C](DataTransferObject):
    """What every write on a chat answers: the chat, its members — the first ones, and how
    many —, and what the caller may do with it next."""

    chat: C
    members: list[str] = Field(default_factory=list)
    member_count: int = 0
    viewer_can: list[ChatAction] = Field(default_factory=list)


class ChatItem[C, S](DataTransferObject):
    """One chat of the caller's list: the chat, its summary — none before its first message —,
    whether something in it is unread for them, how many of their notifications in it are
    unread — the badge —, and how much they are told."""

    chat: C
    summary: S | None = None
    unread: bool = False
    notified: int = 0
    level: NotificationLevel = NotificationLevel.ALL


class ResponseChats[C, S](DataTransferObject):
    """A page of the caller's chats, the newest activity first, and the cursor of the next."""

    chats: list[ChatItem[C, S]]
    cursor: str | None = None


class ChatRole(StrEnum):
    """What an operation on chats is for the chat entity, in the contract (`x-sincpro-role`)."""

    OPEN_CHAT = "open_chat"
    OPEN_DIRECT_CHAT = "open_direct_chat"
    CHANGE_CHAT_MEMBERS = "change_chat_members"
    EDIT_CHAT = "edit_chat"
    CHAT_LIST = "chat_list"


class OpenChat[C, R: DataTransferObject](DataTransferObject):
    """A group or a channel, opened by the caller with its first members.

    CommandOpenChat(name="Collections", members=["luis", "eva"])
    CommandOpenChat(kind=ChatKind.CHANNEL, name="general", topic="Everything else")
    """

    entity_role: ClassVar[ChatRole] = ChatRole.OPEN_CHAT

    kind: ChatKind = ChatKind.GROUP
    name: str
    topic: str = ""
    members: list[str] = Field(default_factory=list)


class OpenDirectChat[C, R: DataTransferObject](DataTransferObject):
    """The caller's direct chat with `person` — opened the first time, the same one after."""

    entity_role: ClassVar[ChatRole] = ChatRole.OPEN_DIRECT_CHAT

    person: str


class ChangeChatMembers[C, R: DataTransferObject](DataTransferObject):
    """People added to the chat, people removed. The caller in `add` joins it; the caller in
    `remove` leaves it."""

    entity_role: ClassVar[ChatRole] = ChatRole.CHANGE_CHAT_MEMBERS

    id: str
    add: list[str] = Field(default_factory=list)
    remove: list[str] = Field(default_factory=list)


class EditChat[C, R: DataTransferObject](DataTransferObject):
    """The chat renamed, its topic changed, archived or brought back — what is left out stays as
    it is."""

    entity_role: ClassVar[ChatRole] = ChatRole.EDIT_CHAT

    id: str
    name: str | None = None
    topic: str | None = None
    archived: bool | None = None


class ChatList[C, R: DataTransferObject](ReadOnly):
    """The chats the caller is a member of — of one `kind` when asked."""

    entity_role: ClassVar[ChatRole] = ChatRole.CHAT_LIST

    kind: ChatKind | None = None
    cursor: str | None = None
    limit: int = Field(default=50, ge=1, le=200)


ROUTES: dict[ChatRole, str] = {
    ChatRole.OPEN_CHAT: "POST ",
    ChatRole.OPEN_DIRECT_CHAT: "POST /direct",
    ChatRole.CHANGE_CHAT_MEMBERS: "PATCH /{id}/members",
    ChatRole.EDIT_CHAT: "PATCH /{id}",
    ChatRole.CHAT_LIST: "GET /mine",
}
"""Where each operation on chats is served under the resource's base (`@rest.resource("/chats")`)."""


def _refused(english: str, spanish: str) -> exceptions.MessageRefused:
    """A refusal, told in the caller's language."""
    return exceptions.MessageRefused(str(MultiLanguage(english, es=spanish)))


_membership: ContextVar[tuple[Chat, Subscription | None] | None] = ContextVar(
    "sincpro_chat_membership", default=None
)
"""The chat the call in play is about, and the caller's membership of it — read once, asked by
every `may` of the call."""


class ChatDirectory[C](EntityReads[C]):
    """The chats: opened, a direct one found or opened, members changed, edited, and the caller's
    list. Inherit it with the chat class, register it with the DTOs it answers; every read
    `EntityReads` answers on the chat is answered too."""

    subscription_class: ClassVar[type[Subscription]] = Subscription
    summary_class: ClassVar[type[ConversationSummary] | None] = ConversationSummary
    """The summary each chat's conversation keeps — the order of the list; none when the
    context keeps none: chats are then ordered by when they were opened."""
    marker_class: ClassVar[type[ReadMarker]] = ReadMarker
    notification_class: ClassVar[type[Notification]] = Notification

    @classmethod
    def resource_route(cls, dto: type) -> str | None:
        """Where `dto` is served under the resource's base, when it is an operation on chats
        (`ROUTES`); a read of the chat it extends takes the core's table."""
        role = getattr(dto, "entity_role", None)
        return ROUTES.get(role) if isinstance(role, ChatRole) else None

    def viewer(self) -> str:
        """Who is calling: the context's user — refused without one."""
        user = self.context.get(ContextKey.USER_ID)
        if not user:
            raise exceptions.ClientError(
                str(
                    MultiLanguage(
                        "A chat is a person's: the call names no user.",
                        es="Un chat es de una persona: la llamada no nombra a ningún usuario.",
                    )
                )
            )
        return str(user)

    def chat_class(self, dto: Any) -> type[Chat]:
        """The chat class `dto` names in its base (`OpenChat[Chat, ResponseChat]`)."""
        found, _ = declared_by(type(dto))
        if not issubclass(found, Chat):
            raise exceptions.ProgrammingError(
                f"{type(dto).__name__} names {found.__name__}, not a Chat class"
            )
        return found

    def subject_of(self, chat: Chat) -> tuple[str, str]:
        """How `chat` is named as a conversation's subject: `("chat.Chat", "0192…")`."""
        bus = use_context().bus
        bounded_context = bus.label if bus is not None else ""
        return f"{bounded_context}.{type(chat).__name__}", chat.id

    def membership_in(self, chat: Chat) -> Subscription | None:
        """The caller's membership of `chat`, none when they are not a member: the one held for
        this answer (`answered`), or read."""
        held = _membership.get()
        if held is not None and held[0] is chat:
            return held[1]
        return chats.membership(
            self.reads_from(),
            type(self).subscription_class,
            self.subject_of(chat),
            self.viewer(),
        )

    def may(self, action: ChatAction, chat: Chat | None, dto: Any) -> bool:
        """Whether this caller may do `action` — to `chat`, none for `OPEN`. A member adds people,
        renames and leaves; anyone joins a channel; the one who opened it removes people and
        archives it; a direct chat's people never change, unless the project says otherwise.
        """
        if action is ChatAction.OPEN:
            return True
        if chat is None:
            return False
        member = self.membership_in(chat)
        open_ = not chat.is_archived
        direct = chat.kind is ChatKind.DIRECT
        return {
            ChatAction.JOIN: open_ and chat.kind is ChatKind.CHANNEL,
            ChatAction.ADD_MEMBERS: open_ and member is not None and not direct,
            ChatAction.REMOVE_MEMBERS: not direct and chat.created_by == self.viewer(),
            ChatAction.LEAVE: member is not None,
            ChatAction.EDIT: open_ and member is not None and not direct,
            ChatAction.ARCHIVE: chat.created_by == self.viewer(),
        }.get(action, False)

    def answered(self, dto: Any, chat: Chat) -> Any:
        """The response `dto` names: the chat, its first members and how many, and what the
        caller may do with it now — their membership read once for every action asked."""
        members, member_count = chats.members_of(
            self.reads_from(), type(self).subscription_class, self.subject_of(chat)
        )
        with ScopedValue(_membership, (chat, self.membership_in(chat))):
            viewer_can = [
                action
                for action in ChatAction
                if action is not ChatAction.OPEN and self.may(action, chat, dto)
            ]
        return declared_by(type(dto))[1](
            chat=chat, members=members, member_count=member_count, viewer_can=viewer_can
        )

    def chat_named(self, dto: Any) -> Chat:
        """The chat `dto.id` names, within the caller's reach — archived too —; a direct or a
        group chat the caller is not a member of is not found: they never learn it exists, nor
        who is in it."""
        chat: Any = self.record_within_reach(self.chat_class(dto), dto.id.strip())
        if chat.kind is not ChatKind.CHANNEL and self.membership_in(chat) is None:
            raise exceptions.MessageNotFound(
                str(MultiLanguage("There is no such chat.", es="No existe ese chat."))
            )
        return chat

    def told(self, chat: Chat) -> None:
        """The chat's conversation told it changed — its members, its name —, once committed."""
        subject = self.subject_of(chat)
        telling.told_after_commit(
            self.reads_from(),
            use_context().notices(),
            f"conversation:{subject[0]}:{subject[1]}",
        )

    def open_chat(self, dto: Any) -> Any:
        """A group or a channel opened by the caller with its first members."""
        if dto.kind is ChatKind.DIRECT:
            raise exceptions.ClientError(
                str(
                    MultiLanguage(
                        "A direct chat is opened with one person: OpenDirectChat.",
                        es="Un chat directo se abre con una persona: OpenDirectChat.",
                    )
                )
            )
        if not self.may(ChatAction.OPEN, None, dto):
            raise _refused("You may not open chats.", "No puedes abrir chats.")
        chat = chats.opened(
            self.reads_from(),
            self.chat_class(dto),
            type(self).subscription_class,
            dto.kind,
            dto.name,
            dto.topic,
            self.viewer(),
            list(dto.members),
            self.subject_of,
        )
        return self.answered(dto, chat)

    def open_direct(self, dto: Any) -> Any:
        """The caller's direct chat with `dto.person`, opened once."""
        person = dto.person.strip()
        if not person or person == self.viewer():
            raise exceptions.ClientError(
                str(
                    MultiLanguage(
                        "A direct chat is with another person.",
                        es="Un chat directo es con otra persona.",
                    )
                )
            )
        if not self.may(ChatAction.OPEN, None, dto):
            raise _refused("You may not open chats.", "No puedes abrir chats.")
        chat = chats.direct(
            self.reads_from(),
            self.chat_class(dto),
            type(self).subscription_class,
            self.viewer(),
            person,
            self.subject_of,
        )
        return self.answered(dto, chat)

    def change_members(self, dto: Any) -> Any:
        """People added and removed — the caller joining or leaving among them."""
        chat = self.chat_named(dto)
        viewer = self.viewer()
        others_added = [one for one in dto.add if one != viewer]
        others_removed = [one for one in dto.remove if one != viewer]
        asked = [
            (viewer in dto.add, ChatAction.JOIN),
            (bool(others_added), ChatAction.ADD_MEMBERS),
            (viewer in dto.remove, ChatAction.LEAVE),
            (bool(others_removed), ChatAction.REMOVE_MEMBERS),
        ]
        for wanted, action in asked:
            if wanted and not self.may(action, chat, dto):
                raise _refused(
                    f"You may not {action.value.replace('_', ' ')} here.",
                    "No puedes cambiar los miembros de este chat.",
                )
        subject = self.subject_of(chat)
        chats.joined(
            self.reads_from(), type(self).subscription_class, chat, subject, list(dto.add)
        )
        chats.left(
            self.reads_from(), type(self).subscription_class, subject, list(dto.remove)
        )
        self.told(chat)
        return self.answered(dto, chat)

    def edit_chat(self, dto: Any) -> Any:
        """The chat renamed, its topic changed, archived or brought back."""
        chat = self.chat_named(dto)
        if (dto.name is not None or dto.topic is not None) and not self.may(
            ChatAction.EDIT, chat, dto
        ):
            raise _refused("You may not change this chat.", "No puedes cambiar este chat.")
        if dto.archived is not None and not self.may(ChatAction.ARCHIVE, chat, dto):
            raise _refused("You may not archive this chat.", "No puedes archivar este chat.")
        if dto.name is not None:
            chat.name = dto.name.strip()
        if dto.topic is not None:
            chat.topic = dto.topic.strip()
        self.reads_from().save(chat)
        if dto.archived is True and not chat.is_archived:
            self.reads_from().archive(chat)
        if dto.archived is False and chat.is_archived:
            chat.restore()
            self.reads_from().save(chat)
        self.told(chat)
        return self.answered(dto, chat)

    def chat_list(self, dto: Any) -> Any:
        """The caller's chats, a page, the newest activity first."""
        chat_class = self.chat_class(dto)
        bus = use_context().bus
        bounded_context = bus.label if bus is not None else ""
        page, cursor = chats.listing(
            self.reads_from(),
            chat_class,
            type(self).summary_class,
            type(self).subscription_class,
            type(self).marker_class,
            type(self).notification_class,
            self.viewer(),
            f"{bounded_context}.{chat_class.__name__}",
            dto.kind,
            dto.cursor,
            dto.limit,
        )
        return declared_by(type(dto))[1](
            chats=[
                {
                    "chat": one.chat,
                    "summary": one.summary,
                    "unread": one.unread,
                    "notified": one.notified,
                    "level": one.level,
                }
                for one in page
            ],
            cursor=cursor,
        )

    def execute(self, dto: Any) -> Any:
        """Each chat DTO to its use case; a read of the chat entity — `Get`, `GetMany`,
        `Search`, `LiteralSearch` — answered within what the caller sees (`VisibleChats`): their
        chats and the channels. A private chat is never answered to anyone else."""
        match dto:
            case OpenChat():
                return self.open_chat(dto)
            case OpenDirectChat():
                return self.open_direct(dto)
            case ChangeChatMembers():
                return self.change_members(dto)
            case EditChat():
                return self.edit_chat(dto)
            case ChatList():
                return self.chat_list(dto)
            case _:
                pass
        chat_class = self.chat_class(dto)
        bus = use_context().bus
        subject_type = f"{bus.label if bus is not None else ''}.{chat_class.__name__}"
        visible = chats.VisibleChats(
            chat_class,
            chats.member_of(
                self.reads_from(), type(self).subscription_class, subject_type, self.viewer()
            ),
        )
        with DataFilters.applied(visible):
            return super().execute(dto)


class ChatConversation[C](EntityConversation[C]):
    """A chat's conversation: the one a record has — post, edit, react, pin, redact, revisions,
    threads, files, the timeline —, read and written by the chat's members. An open channel is
    read by everybody who reaches it; a direct or a group chat by its members alone — for
    anyone else it does not exist."""

    subscription_class: ClassVar[type[Subscription]] = Subscription

    def about(self, dto: Any) -> tuple[type, tuple[str, str], tuple[type, str]]:
        """The chat the call is about — read within reach, archived too — and the caller's
        membership of it: a direct or a group chat the caller is not in is not found."""
        entity, chat = self.reached(dto)
        entity, subject, record = self.about_record(entity, chat)
        member = chats.membership(
            self.reads_from(), type(self).subscription_class, subject, self.viewer()
        )
        if member is None and chat.kind is not ChatKind.CHANNEL:
            raise exceptions.MessageNotFound(
                str(
                    MultiLanguage(
                        "There is no such chat.",
                        es="No existe ese chat.",
                    )
                )
            )
        _membership.set((chat, member))
        return entity, subject, record

    def follow(self, dto: Any) -> Any:
        """The caller's level in the chat — a member's only: who is not one joins first."""
        self.about(dto)
        held = _membership.get()
        if held is None or held[1] is None:
            raise _refused("Join the chat to follow it.", "Únete al chat para seguirlo.")
        return super().follow(dto)

    def execute(self, dto: Any) -> Any:
        """The conversation's DTOs, with the chat and the caller's membership read once per
        call and let go of after it. Only the conversation's: a read of the chat entity here
        would answer private chats to anyone."""
        if not isinstance(
            dto,
            (
                PostMessage,
                EditMessage,
                ChangeMessage,
                ReactToMessage,
                Timeline,
                MessageRevisions,
                FollowConversation,
                MarkConversationRead,
                ReceiveMessage,
            ),
        ):
            raise exceptions.ProgrammingError(
                f"{type(self).__name__} answers a chat's conversation, not "
                f"{type(dto).__name__}: chats are read through ChatList"
            )
        with ScopedValue(_membership, None):
            return super().execute(dto)

    def may(self, action: MessageAction, message: Message | None, dto: Any) -> bool:
        """Whether this caller may do `action` in the chat: its members post, react and pin, and
        change what they said; nobody writes in an archived chat; a chat holds no internal
        notes, and takes no message a channel brought (`RECEIVE`) unless the project grants it
        to its webhook. Asked after `about`, which read the chat and the membership once."""
        held = _membership.get()
        if held is None:
            return False
        chat, member = held
        if member is None or action in (
            MessageAction.POST_INTERNAL,
            MessageAction.READ_INTERNAL,
            MessageAction.RECEIVE,
        ):
            return False
        if chat.is_archived:
            return False
        if action in (
            MessageAction.EDIT,
            MessageAction.DELETE,
            MessageAction.RESTORE,
            MessageAction.REDACT,
        ):
            return message is not None and message.author == self.viewer()
        return True
