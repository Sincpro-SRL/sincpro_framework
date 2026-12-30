"""The event-driven side of a conversation: the one subscriber of the messages' events, and an
inbox.

    @sales.feature([SalesMessageEvent])                     the subscriber: a Feature that takes
    class SalesConversationEvents(ConversationEvents):       the messages' event
        summary_class = ConversationSummary                  «Por responder», when mapped

        def channels_for(self, subscription, event):
            email = self.directory.email_of(subscription.subscriber)
            return [(self.email, email)] if email else []

        def answers(self, event) -> bool:
            return self.directory.is_staff(event.actor)

    class ResponseMyInbox(ResponseInbox[Notification]): pass
    class QueryMyInbox(Inbox[ResponseMyInbox]): pass
    class CommandReadMyNotifications(MarkNotificationsRead[ResponseNotificationsRead]): pass

    @sales.feature([QueryMyInbox, CommandReadMyNotifications])
    class MyInbox(NotificationInbox): pass

The subscriber runs where the events are delivered — in the same process after the commit
(`publish_on_commit`), or in a worker behind a broker —, never inside the write of the message.
A bus takes one Feature per event, so this one does every reaction: followers, notifications
through the channels, and — with a `summary_class` — each record's summary. Which classes are
written is what the class says, the framework's own unless the context maps its own.
"""

from typing import Any, ClassVar

from pydantic import Field

from sincpro_framework.context import ContextKey, use_context
from sincpro_framework.data_layer.store import ChangeNotices
from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.multi_language import MultiLanguage
from sincpro_framework.plugins.conversations.domain import exceptions
from sincpro_framework.plugins.conversations.domain.channels import Channel, Delivery
from sincpro_framework.plugins.conversations.domain.message import (
    Message,
    MessageChange,
    MessageEvent,
)
from sincpro_framework.plugins.conversations.domain.subscription import (
    Notification,
    Subscription,
)
from sincpro_framework.plugins.conversations.domain.summary import ConversationSummary
from sincpro_framework.plugins.conversations.services import (
    delivering,
    notifying,
    reading,
    summaries,
    threads,
)
from sincpro_framework.plugins.conversations.services.committed import once_committed
from sincpro_framework.sincpro_abstractions import DataTransferObject, Feature, ReadOnly
from sincpro_framework.sincpro_logger import logger


class ResponseInbox[N](DataTransferObject):
    """A page of the caller's notifications, newest first, the cursor of the next page, and how
    many are unread — the badge."""

    notifications: list[N]
    cursor: str | None = None
    unread: int = 0
    topic: str = ""
    """What the caller's new notifications are told on (`inbox:sales:<user>`)."""
    position: str = ""
    """Where the topic stood before the page was read."""


class ResponseNotificationsRead(DataTransferObject):
    """How many notifications the call marked read."""

    marked: int


class Inbox[R: DataTransferObject](ReadOnly):
    """The caller's notifications."""

    unread_only: bool = False
    cursor: str | None = None
    limit: int = Field(default=50, ge=1, le=200)

    @classmethod
    def notice_topic(cls, bounded_context: str, key: str) -> str:
        """The topic of the inbox of the person `key` names — only theirs answers it."""
        return f"inbox:{bounded_context}:{key}"


class MarkNotificationsRead[R: DataTransferObject](DataTransferObject):
    """The caller read these notifications — every unread one when `ids` is empty."""

    ids: list[str] = Field(default_factory=list)


def _response(dto: Any) -> type:
    """The response the DTO named in its base — `ResponseMyInbox` for a
    `QueryMyInbox(Inbox[ResponseMyInbox])`."""
    for klass in type(dto).__mro__:
        generic = getattr(klass, "__pydantic_generic_metadata__", None) or {}
        if generic.get("origin") in (Inbox, MarkNotificationsRead) and generic.get("args"):
            return generic["args"][0]
    raise exceptions.ProgrammingError(
        f"{type(dto).__name__} names no response: class {type(dto).__name__}"
        "(Inbox[ResponseMyInbox])"
    )


def _repository(feature: Any) -> IRepository:
    """The dependency named `repository`, refused when the bus has none."""
    repository = getattr(feature, "repository", None)
    if not isinstance(repository, IRepository):
        raise exceptions.ProgrammingError(
            f"{type(feature).__name__} writes through the dependency named 'repository', and "
            "the bus has none"
        )
    return repository


def _told(notices: ChangeNotices, topic: str, position: str) -> None:
    """`topic` stands at `position` now, where the context saves its notices. What was stored
    stays stored when the notice cannot be told: a client streaming it reads the position
    again."""
    try:
        notices.notify(topic, position)
    except Exception as error:
        logger.warning(f"{topic}: its change was not told: {error}")


class ConversationEvents(Feature):
    """What a conversation does once its messages changed: who follows it, who is told and
    through which channels, and — with a `summary_class` — what each record's conversation is
    now. Register it with the context's message event; override what the project decides."""

    subscription_class: ClassVar[type[Subscription]] = Subscription
    notification_class: ClassVar[type[Notification]] = Notification
    delivery_class: ClassVar[type[Delivery]] = Delivery
    """Each notification through each channel — `Delivery`, mapped by the context when it
    tells through any channel."""

    summary_class: ClassVar[type[ConversationSummary] | None] = None
    """The summary kept per record (`ConversationSummary`, mapped by the context) — none kept
    unless the class names it."""
    message_class: ClassVar[type[Message]] = Message
    """Read for what a message says when its events carry a reference (`EventPayload`)."""

    def mentioned(self, event: MessageEvent) -> list[str]:
        """The people a post names, by the id they follow with — its mentions of a `User`,
        unless the project says what a person is:

            def mentioned(self, event) -> list[str]:
                return [ref.key for ref in event.mentions if ref.entity == "Member"]
        """
        return [ref.key for ref in event.mentions if ref.entity == "User"]

    def notifies(self, event: MessageEvent) -> bool:
        """Whether `event` tells anybody — a post, unless the project says otherwise."""
        return event.change == MessageChange.POSTED

    def receives(self, subscription: Subscription, event: MessageEvent) -> bool:
        """Whether this follower is told — everybody but for an internal note, which tells
        nobody unless the project says who reads notes:

            def receives(self, subscription, event) -> bool:
                return not event.internal or self.directory.is_staff(subscription.subscriber)
        """
        return not event.internal

    def channels_for(
        self, subscription: Subscription, event: MessageEvent
    ) -> list[tuple[Channel, str]]:
        """Where this follower is reached beyond the application — each channel with its address
        for them. None unless the project says: the notification is stored, the inbox shows it.
        """
        return []

    def answers(self, event: MessageEvent) -> bool:
        """Whether this post answers the conversation — the side that replies: the staff, the
        seller. Every post answers unless the project says, so nothing waits until it does:

            def answers(self, event) -> bool:
                return self.directory.is_staff(event.actor)
        """
        return True

    def participants(self, event: MessageEvent) -> list[str] | None:
        """Who a reply in a thread tells: the root's author and whoever replied in it — none for
        the main timeline, where every follower's level decides."""
        if not event.thread_id:
            return None
        return threads.participants(_repository(self), type(self).message_class, event)

    def execute(self, dto: Any) -> Any:
        """A message event: summed up when the class keeps summaries, and told to the followers
        when `notifies` says so — the deliveries sent and the inboxes told once committed."""
        if not isinstance(dto, MessageEvent):
            return None
        repository = _repository(self)
        bus = use_context().bus
        bounded_context = bus.label if bus is not None else ""
        summary_class = type(self).summary_class
        if summary_class is not None:
            summaries.summarize(repository, dto, summary_class, self.answers)
        if not self.notifies(dto):
            return None
        made, queued = notifying.notify(
            repository,
            dto,
            type(self).subscription_class,
            type(self).notification_class,
            type(self).delivery_class,
            lambda subscription: self.receives(subscription, dto),
            lambda subscription: self.channels_for(subscription, dto),
            self.mentioned(dto),
            type(self).message_class,
            self.participants(dto),
        )
        notices = use_context().notices()

        def sent() -> None:
            delivering.send(repository, queued)
            for notification in made:
                _told(
                    notices,
                    f"inbox:{bounded_context}:{notification.recipient}",
                    notification.id,
                )

        once_committed(repository, sent)
        return None


class NotificationInbox(Feature):
    """The caller's notifications: `Inbox` reads them, `MarkNotificationsRead` marks them."""

    notification_class: ClassVar[type[Notification]] = Notification

    @classmethod
    def resource_route(cls, dto: type) -> str | None:
        """Where the inbox is served under its base (`@rest.resource("/inbox")`): read at the
        base, marked read beneath it.

            resource_route(QueryMyInbox)                ->  "GET "
            resource_route(CommandReadMyNotifications)  ->  "PUT /read"
        """
        if issubclass(dto, Inbox):
            return "GET "
        if issubclass(dto, MarkNotificationsRead):
            return "PUT /read"
        return None

    def recipient(self) -> str:
        """Whose inbox: the context's user — refused without one."""
        user = self.context.get(ContextKey.USER_ID)
        if not user:
            raise exceptions.ClientError(
                str(
                    MultiLanguage(
                        "An inbox is a person's: the call names no user.",
                        es="Una bandeja es de una persona: la llamada no nombra a ningún usuario.",
                    )
                )
            )
        return str(user)

    def execute(self, dto: Any) -> Any:
        """An `Inbox` read, or a `MarkNotificationsRead` written."""
        response = _response(dto)
        match dto:
            case Inbox():
                bus = use_context().bus
                topic = f"inbox:{bus.label if bus is not None else ''}:{self.recipient()}"
                position = use_context().notices().positions([topic])[0].position
                page, cursor, unread = reading.inbox(
                    _repository(self),
                    type(self).notification_class,
                    self.recipient(),
                    dto.unread_only,
                    dto.cursor,
                    dto.limit,
                )
                return response(
                    notifications=page,
                    cursor=cursor,
                    unread=unread,
                    topic=topic,
                    position=position,
                )
            case MarkNotificationsRead():
                marked = reading.mark_notifications_read(
                    _repository(self),
                    type(self).notification_class,
                    self.recipient(),
                    list(dto.ids),
                )
                return response(marked=marked)
            case _:
                raise exceptions.ProgrammingError(
                    f"{type(self).__name__} answers Inbox and MarkNotificationsRead, not "
                    f"{type(dto).__name__}"
                )
