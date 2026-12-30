"""A chat: a conversation of its own, with no record behind it — a direct message between two
people, a private group, an open channel. A chat is a record like any other, so everything a
record's conversation does — post, edit, react, pin, redact, revisions, threads, files, the
timeline, the live topic — works on it unchanged; what it adds is who takes part.

    Chat(kind=ChatKind.DIRECT, direct_key="ana|luis")      the one chat of two people
    Chat(kind=ChatKind.GROUP, name="Collections")             invite-only
    Chat(kind=ChatKind.CHANNEL, name="general")             anyone joins, members write

Its members are its followers (`SubscriptionReason.MEMBER`), each told by their own
`NotificationLevel`: every post in a direct or a group chat, what names them in a channel — as
Slack's and Discuss's are.
"""

from dataclasses import dataclass, field
from enum import StrEnum
from urllib.parse import quote, unquote

from sincpro_framework.ddd.entity.entity import Entity
from sincpro_framework.ddd.entity.mixins.archivable import ArchivableMixin
from sincpro_framework.plugins.conversations.domain.subscription import NotificationLevel


class ChatKind(StrEnum):
    """What kind of chat it is — who may join it and how much its members are told."""

    DIRECT = "direct"
    """Two people, one chat for them: never more members, never renamed."""
    GROUP = "group"
    """Private: its members add whom they want; nobody joins on their own."""
    CHANNEL = "channel"
    """Open: anyone who reaches it reads it and joins; its members write."""

    def default_level(self) -> NotificationLevel:
        """How much a member is told unless they choose: every post in a direct or a group chat,
        what names them in a channel."""
        return (
            NotificationLevel.MENTIONS if self is ChatKind.CHANNEL else NotificationLevel.ALL
        )


class ChatAction(StrEnum):
    """What a caller may do with a chat — what `ChatDirectory.may` is asked and `viewer_can`
    answers."""

    OPEN = "open"
    JOIN = "join"
    ADD_MEMBERS = "add_members"
    REMOVE_MEMBERS = "remove_members"
    LEAVE = "leave"
    EDIT = "edit"
    ARCHIVE = "archive"


DIRECT_SEPARATOR = "|"
"""What joins the two people of a direct chat in its `direct_key`."""


@dataclass(kw_only=True)
class Chat(ArchivableMixin, Entity):
    """A conversation of its own: its `kind`, its `name` and `topic`, who opened it, and — for a
    direct chat — the key of its two people (`direct_key`), held unique, so two people have
    one. Archived, it is read and never written."""

    kind: ChatKind = field(
        default=ChatKind.GROUP, metadata={"label": {"default": "Kind", "es": "Tipo"}}
    )
    name: str = field(default="", metadata={"label": {"default": "Name", "es": "Nombre"}})
    topic: str = field(default="", metadata={"label": {"default": "Topic", "es": "Tema"}})
    created_by: str = field(
        default="", metadata={"label": {"default": "Opened by", "es": "Abierto por"}}
    )
    direct_key: str | None = field(
        default=None, metadata={"label": {"default": "Direct key", "es": "Clave directa"}}
    )

    @staticmethod
    def key_of(people: list[str]) -> str:
        """The `direct_key` of two people, whatever their order — each person's id encoded, so
        an id that holds the separator never makes the key of another pair.

        Chat.key_of(["luis", "ana"])     ->  "ana|luis"
        Chat.key_of(["a|b", "c"])        ->  "a%7Cb|c"      never the key of ["a", "b|c"]
        """
        return DIRECT_SEPARATOR.join(sorted(quote(one, safe="") for one in people))

    def people(self) -> list[str]:
        """The two people of a direct chat, read off its key — none for another kind."""
        if self.kind is not ChatKind.DIRECT or not self.direct_key:
            return []
        return [unquote(one) for one in self.direct_key.split(DIRECT_SEPARATOR)]
