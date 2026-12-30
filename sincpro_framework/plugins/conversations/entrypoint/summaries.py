"""The caller's list of conversations: the ones they follow, the newest activity first.

    class ResponseMyConversations(ResponseConversations[ConversationSummary]): pass
    class QueryMyConversations(ConversationList[ResponseMyConversations]): pass

    @sales.feature([QueryMyConversations])
    class MyConversations(ConversationListing): pass

    sales(QueryMyConversations(awaiting_only=True))       «Por responder»

The summaries it lists are kept by `ConversationEvents` (its `summary_class`). They are entities
like any other: a back office lists, filters and counts them with its own `Search` —
`awaiting_reply` per `subject_type`, the oldest `awaiting_since` first.
"""

from typing import Any, ClassVar

from pydantic import Field

from sincpro_framework.context import ContextKey
from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.multi_language import MultiLanguage
from sincpro_framework.plugins.conversations.domain import exceptions
from sincpro_framework.plugins.conversations.domain.subscription import (
    Notification,
    NotificationLevel,
    ReadMarker,
    Subscription,
)
from sincpro_framework.plugins.conversations.domain.summary import ConversationSummary
from sincpro_framework.plugins.conversations.services import summaries
from sincpro_framework.sincpro_abstractions import DataTransferObject, Feature, ReadOnly


class ConversationItem[S](DataTransferObject):
    """One conversation the caller follows: its summary, whether something in it is unread
    for them (its last message past their read marker), how many of their notifications in it
    are unread — the badge: mentions, and every post where they are told all —, and how much
    they are told (`NotificationLevel`)."""

    summary: S
    unread: bool = False
    notified: int = 0
    level: NotificationLevel = NotificationLevel.ALL


class ResponseConversations[S](DataTransferObject):
    """A page of the caller's conversations, the newest activity first, and the cursor of the
    next page."""

    conversations: list[ConversationItem[S]]
    cursor: str | None = None


class ConversationList[R: DataTransferObject](ReadOnly):
    """The conversations the caller follows — only the ones waiting for a reply with
    `awaiting_only`."""

    awaiting_only: bool = False
    cursor: str | None = None
    limit: int = Field(default=50, ge=1, le=200)


def _response(dto: Any) -> type:
    """The response the DTO named in its base."""
    for klass in type(dto).__mro__:
        generic = getattr(klass, "__pydantic_generic_metadata__", None) or {}
        if generic.get("origin") is ConversationList and generic.get("args"):
            return generic["args"][0]
    raise exceptions.ProgrammingError(
        f"{type(dto).__name__} names no response: class {type(dto).__name__}"
        "(ConversationList[ResponseMyConversations])"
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


class ConversationListing(Feature):
    """Answers `ConversationList`: the summaries of the conversations the caller follows."""

    summary_class: ClassVar[type[ConversationSummary]] = ConversationSummary
    subscription_class: ClassVar[type[Subscription]] = Subscription
    marker_class: ClassVar[type[ReadMarker]] = ReadMarker
    notification_class: ClassVar[type[Notification]] = Notification

    @classmethod
    def resource_route(cls, dto: type) -> str | None:
        """The caller's conversations, read at the resource's base
        (`@rest.resource("/conversations")` -> `GET /conversations`)."""
        return "GET " if issubclass(dto, ConversationList) else None

    def person(self) -> str:
        """Whose list: the context's user — refused without one."""
        user = self.context.get(ContextKey.USER_ID)
        if not user:
            raise exceptions.ClientError(
                str(
                    MultiLanguage(
                        "A list of conversations is a person's: the call names no user.",
                        es="Una lista de conversaciones es de una persona: la llamada no nombra "
                        "a ningún usuario.",
                    )
                )
            )
        return str(user)

    def execute(self, dto: Any) -> Any:
        """The caller's list, a page."""
        if not isinstance(dto, ConversationList):
            raise exceptions.ProgrammingError(
                f"{type(self).__name__} answers ConversationList, not {type(dto).__name__}"
            )
        page, cursor = summaries.listing(
            _repository(self),
            type(self).summary_class,
            type(self).subscription_class,
            type(self).marker_class,
            type(self).notification_class,
            self.person(),
            dto.awaiting_only,
            dto.cursor,
            dto.limit,
        )
        return _response(dto)(
            conversations=[
                {
                    "summary": one.summary,
                    "unread": one.unread,
                    "notified": one.notified,
                    "level": one.level,
                }
                for one in page
            ],
            cursor=cursor,
        )
