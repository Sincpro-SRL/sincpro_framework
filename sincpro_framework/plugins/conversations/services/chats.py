"""Chats: opened, a direct one found or opened once, members added and removed, renamed or archived
— and the caller's chats, the newest activity first, each with what is unread for them.

    opened(repo, Chat, Subscription, ChatKind.GROUP, "Collections", "", "ana", ["luis"], subject_of)
    direct(repo, Chat, Subscription, "ana", "luis", subject_of)      ->  the one chat of the two
    listing(repo, Chat, ConversationSummary, Subscription, ReadMarker, Notification, "ana",
            "chat.Chat", None, None, 50)

Members are subscriptions (`SubscriptionReason.MEMBER`), each told by its level — the kind's
default unless the member chose.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.criteria import (
    All,
    Any_,
    Condition,
    CountMode,
    Criteria,
    Operator,
    Pagination,
    Sort,
)
from sincpro_framework.ddd.exceptions import DuplicateAggregate
from sincpro_framework.ddd.repositories.data_filters import DataFilter
from sincpro_framework.plugins.conversations.domain.chat import Chat, ChatKind
from sincpro_framework.plugins.conversations.domain.subscription import (
    Notification,
    NotificationLevel,
    ReadMarker,
    Subscription,
    SubscriptionReason,
)
from sincpro_framework.plugins.conversations.domain.summary import ConversationSummary
from sincpro_framework.plugins.conversations.services.committed import apart, saved_apart
from sincpro_framework.plugins.conversations.services.summaries import (
    exactly,
    unread_notifications,
)

type SubjectOf = Callable[[Chat], tuple[str, str]]
"""How a chat is named as a conversation's subject — `("chat.Chat", "0192…")`."""

MEMBERS_SHOWN = 50
"""How many members an answer names; the rest are counted."""


@dataclass(frozen=True)
class ChatListed:
    """One chat of a person's list: the chat, its summary — none before its first message —,
    whether something in it is unread for them, how many of their notifications in it are
    unread, and how much they are told."""

    chat: Chat
    summary: ConversationSummary | None
    unread: bool
    notified: int
    level: NotificationLevel


class VisibleChats(DataFilter):
    """What a caller sees of the chats: the ones they are a member of, and the channels — every
    read of the chat entity a `ChatDirectory` answers (`Get`, `GetMany`, `Search`,
    `LiteralSearch`), so a private chat is never answered to anyone else, through any read.

        with DataFilters.applied(VisibleChats(Chat, ("c1", "c7"))):
            repository.search(Chat, criteria)   ->  … AND (kind = 'channel' OR id IN ('c1', 'c7'))

    A view, not an isolation: it narrows reads and leaves writes to the use cases that check
    them (`guards_writes = False`)."""

    name = "visible_chats"
    guards_writes = False

    def __init__(self, chat_class: type[Chat], member_of: tuple[str, ...]) -> None:
        """`member_of` are the ids of the chats of `chat_class` the caller is a member of."""
        self.chat_class = chat_class
        self.member_of = member_of

    def caller_key(self) -> str | None:
        """Who it is computed for: an answer read through it is never shared with another
        caller."""
        return ",".join(self.member_of)

    def criteria(self, aggregate: type) -> Criteria | None:
        """The channels and the caller's chats, for a read of the chat class."""
        if not (isinstance(aggregate, type) and issubclass(aggregate, self.chat_class)):
            return None
        return Criteria(
            selection=Any_(
                any=[
                    Condition(field="kind", value=ChatKind.CHANNEL),
                    Condition(field="id", operator=Operator.IN, value=list(self.member_of)),
                ]
            )
        )


def member_of(
    repository: IRepository,
    subscription_class: type[Subscription],
    subject_type: str,
    person: str,
) -> tuple[str, ...]:
    """The ids of the chats of `subject_type` `person` is a member of — one read of their
    memberships."""
    found: Any = repository.fetch_all(
        subscription_class,
        Criteria(
            selection=All(
                all=[
                    Condition(field="subscriber", value=person),
                    Condition(field="subject_type", value=subject_type),
                    Condition(field="reason", value=SubscriptionReason.MEMBER),
                ]
            )
        ),
    )
    return tuple(sorted(one.subject_id for one in found))


def members_of(
    repository: IRepository, subscription_class: type[Subscription], subject: tuple[str, str]
) -> tuple[list[str], int]:
    """The first members of the chat `subject` names (`MEMBERS_SHOWN`), the earliest first, and
    how many it has."""
    page: Any = repository.search(
        subscription_class,
        Criteria(
            selection=All(
                all=[
                    Condition(field="subject_type", value=subject[0]),
                    Condition(field="subject_id", value=subject[1]),
                    Condition(field="reason", value=SubscriptionReason.MEMBER),
                ]
            ),
            order=Sort.parse("id"),
            pagination=Pagination(limit=MEMBERS_SHOWN),
            count=CountMode.EXACT,
        ),
    )
    return [one.subscriber for one in page], page.count.value


def membership(
    repository: IRepository,
    subscription_class: type[Subscription],
    subject: tuple[str, str],
    person: str,
) -> Subscription | None:
    """`person`'s membership of the chat — none when they are not a member."""
    found: Any = repository.fetch_all(
        subscription_class,
        Criteria(
            selection=All(
                all=[
                    Condition(field="subject_type", value=subject[0]),
                    Condition(field="subject_id", value=subject[1]),
                    Condition(field="subscriber", value=person),
                    Condition(field="reason", value=SubscriptionReason.MEMBER),
                ]
            )
        ),
    )
    return found[0] if found else None


def _following(
    repository: IRepository,
    subscription_class: type[Subscription],
    subject: tuple[str, str],
    people: list[str],
) -> dict[str, Subscription]:
    """What each of `people` who follows the chat follows it as — a member, or who left it."""
    found: Any = repository.fetch_all(
        subscription_class,
        Criteria(
            selection=All(
                all=[
                    Condition(field="subject_type", value=subject[0]),
                    Condition(field="subject_id", value=subject[1]),
                    Condition(field="subscriber", operator=Operator.IN, value=people),
                ]
            )
        ),
    )
    return {one.subscriber: one for one in found}


def joined(
    repository: IRepository,
    subscription_class: type[Subscription],
    chat: Chat,
    subject: tuple[str, str],
    people: list[str],
) -> list[str]:
    """Each of `people` a member of `chat`, at the kind's level — one who followed it already
    becomes a member, keeping the level they chose; one who left it comes back at the kind's
    level; one who is a member already stays as is. Answers who joined."""
    asked = list(dict.fromkeys(one for one in people if one))
    held = _following(repository, subscription_class, subject, asked)
    back = [one for one in held.values() if one.reason is not SubscriptionReason.MEMBER]
    for member in back:
        if member.reason is SubscriptionReason.LEFT:
            member.level = chat.kind.default_level()
        member.reason = SubscriptionReason.MEMBER
    repository.save(back)
    new = [
        subscription_class(
            subject_type=subject[0],
            subject_id=subject[1],
            subscriber=person,
            level=chat.kind.default_level(),
            reason=SubscriptionReason.MEMBER,
        )
        for person in asked
        if person not in held
    ]
    members = {one.subscriber for one in [*back, *saved_apart(repository, new)]}
    return [person for person in asked if person in members]


def left(
    repository: IRepository,
    subscription_class: type[Subscription],
    subject: tuple[str, str],
    people: list[str],
) -> list[str]:
    """Each of `people` no longer a member of the chat: their row stays as `LEFT`, told nothing
    — so the conversation is still known as a chat once everybody left it. Answers who left.
    """
    held = _following(repository, subscription_class, subject, people)
    members = [one for one in held.values() if one.reason is SubscriptionReason.MEMBER]
    for member in members:
        member.reason = SubscriptionReason.LEFT
        member.level = NotificationLevel.NOTHING
    repository.save(members)
    gone = {one.subscriber for one in members}
    return [person for person in dict.fromkeys(people) if person in gone]


def opened(
    repository: IRepository,
    chat_class: type[Chat],
    subscription_class: type[Subscription],
    kind: ChatKind,
    name: str,
    topic: str,
    creator: str,
    members: list[str],
    subject_of: SubjectOf,
) -> Chat:
    """A group or a channel opened by `creator`, its members — the creator among them —
    joined."""
    chat = chat_class(kind=kind, name=name.strip(), topic=topic.strip(), created_by=creator)
    repository.save(chat)
    joined(repository, subscription_class, chat, subject_of(chat), [creator, *members])
    return chat


def direct(
    repository: IRepository,
    chat_class: type[Chat],
    subscription_class: type[Subscription],
    creator: str,
    person: str,
    subject_of: SubjectOf,
) -> Chat:
    """The one direct chat of `creator` and `person`: found by their key, or opened — two calls
    that open it at once meet on its unique key, and the second reads the first's. Both are
    members, whoever left it before."""
    key = Chat.key_of([creator, person])

    def found() -> Chat | None:
        held: Any = repository.fetch_all(
            chat_class, Criteria(selection=Condition(field="direct_key", value=key))
        )
        return held[0] if held else None

    chat = found()
    if chat is None:
        chat = chat_class(kind=ChatKind.DIRECT, created_by=creator, direct_key=key)
        try:
            with apart(repository):
                repository.save(chat)
        except DuplicateAggregate:
            chat = found()
            if chat is None:
                raise
    joined(repository, subscription_class, chat, subject_of(chat), [creator, person])
    return chat


def listing(
    repository: IRepository,
    chat_class: type[Chat],
    summary_class: type[ConversationSummary] | None,
    subscription_class: type[Subscription],
    marker_class: type[ReadMarker],
    notification_class: type[Notification],
    person: str,
    subject_type: str,
    kind: ChatKind | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[ChatListed], str | None]:
    """A page of the chats `person` is a member of, the newest activity first — a chat with no
    message yet by when it was opened.

    1. Their memberships of this kind of chat: one read, by the `(subscriber)` index.
    2. Those chats — of one `kind`, when asked —, live ones only.
    3. Their summaries, when the context keeps them, for the last activity of each.
    4. Ordered by it (UUID v7: time), resumed past `cursor`, cut at `limit`.
    5. Their read markers — unread when the last message is past theirs — and their unread
       notifications in each, counted.
    Final: the page, and the cursor of the next one when more are left.
    """
    memberships: Any = repository.fetch_all(
        subscription_class,
        Criteria(
            selection=All(
                all=[
                    Condition(field="subscriber", value=person),
                    Condition(field="subject_type", value=subject_type),
                    Condition(field="reason", value=SubscriptionReason.MEMBER),
                ]
            )
        ),
    )
    level = {one.subject_id: one.level for one in memberships}
    if not level:
        return [], None
    parts: list[Any] = [Condition(field="id", operator=Operator.IN, value=sorted(level))]
    if kind is not None:
        parts.append(Condition(field="kind", value=kind))
    chats: Any = repository.fetch_all(chat_class, Criteria(selection=All(all=parts)))
    summaries: dict[str, ConversationSummary] = {}
    if summary_class is not None and chats:
        found: Any = repository.fetch_all(
            summary_class,
            Criteria(selection=exactly([(subject_type, one.id) for one in chats])),
        )
        summaries = {one.subject_id: one for one in found}

    def activity(chat: Chat) -> str:
        summary = summaries.get(chat.id)
        return (
            summary.last_message_id
            if summary is not None and summary.last_message_id
            else chat.id
        )

    ordered = sorted(chats, key=activity, reverse=True)
    if cursor is not None:
        ordered = [one for one in ordered if activity(one) < cursor]
    page = ordered[:limit]
    markers: Any = (
        repository.fetch_all(
            marker_class,
            Criteria(
                selection=All(
                    all=[
                        Condition(field="reader", value=person),
                        exactly([(subject_type, one.id) for one in page]),
                    ]
                )
            ),
        )
        if page
        else []
    )
    read = {one.subject_id: one.last_read for one in markers}
    with_summary = [summaries[one.id] for one in page if one.id in summaries]
    notified = unread_notifications(repository, notification_class, person, with_summary)
    listed = [
        ChatListed(
            chat,
            summaries.get(chat.id),
            chat.id in summaries
            and summaries[chat.id].last_message_id > read.get(chat.id, ""),
            notified.get((subject_type, chat.id), 0),
            level[chat.id],
        )
        for chat in page
    ]
    more = len(ordered) > limit
    return listed, (activity(page[-1]) if more and page else None)
