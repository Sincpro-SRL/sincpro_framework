"""What the conversations a bus registered leave that will hurt — read at startup, one sentence
each.

    find_conversation_problems(shop)
    ->  ["shop.OrderConversation does not override may: whoever reads an order writes and reads
          its internal notes", …]
"""

from typing import TYPE_CHECKING

from sincpro_framework.ddd import IRepository
from sincpro_framework.ddd.criteria import CountMode, Criteria, Pagination
from sincpro_framework.ddd.events import DeliverableEventMixin
from sincpro_framework.ddd.reads.reads import declared_by
from sincpro_framework.plugins.conversations.domain.generic_arguments import generic_arguments
from sincpro_framework.plugins.conversations.domain.message import MessageEvent
from sincpro_framework.plugins.conversations.entrypoint.deliveries import ChannelDeliveries
from sincpro_framework.plugins.conversations.entrypoint.entity_conversation import (
    EntityConversation,
    ResponseTimeline,
    Timeline,
)
from sincpro_framework.plugins.conversations.entrypoint.notifications import (
    ConversationEvents,
    NotificationInbox,
)
from sincpro_framework.plugins.conversations.entrypoint.summaries import ConversationListing

if TYPE_CHECKING:
    from sincpro_framework.bounded_context import BoundedContext


def _stored(bounded_context: "BoundedContext") -> list[type]:
    """Every class the conversations of `bounded_context` read and write in its repository: each
    timeline's message class, and what the events, the inbox, the listing and the deliveries
    keep — the deliveries once a subscriber tells through a channel."""
    found: list[type] = []
    for dto, handler in bounded_context.feature_handlers().items():
        held: list[type | None] = []
        if issubclass(handler, EntityConversation) and issubclass(dto, Timeline):
            held.append(generic_arguments(declared_by(dto)[1], ResponseTimeline)[0])
        if issubclass(handler, ConversationEvents):
            held += [
                handler.subscription_class,
                handler.notification_class,
                handler.summary_class,
            ]
            if handler.channels_for is not ConversationEvents.channels_for:
                held.append(handler.delivery_class)
        if issubclass(handler, NotificationInbox):
            held.append(handler.notification_class)
        if issubclass(handler, ConversationListing):
            held += [handler.summary_class, handler.subscription_class]
        if issubclass(handler, ChannelDeliveries):
            held.append(handler.delivery_class)
        found += [one for one in held if isinstance(one, type) and one not in found]
    return found


def find_conversation_problems(bounded_context: "BoundedContext") -> list[str]:
    """What the conversations `bounded_context` registered leave that will hurt, one sentence
    each.

    - A conversation whose `may` is the framework's: whoever reads the record writes and reads
      its internal notes.
    - Conversations and no `ConversationEvents`: nobody follows them, nobody is told, nothing
      is summed up, and a screen streaming one is never told it changed.
    - A message class whose events no `ConversationEvents` hears — its `event_class` left as
      the framework's `MessageEvent`, or another than the one registered: no conversation is
      told, nobody notified.
    - A message event `ConversationEvents` hears that is not `DeliverableEventMixin`:
      `publish_on_commit` never hands it on, so it is heard only when published by hand.
    - A class the conversations keep that the repository does not read — a table not mapped:
      the first call that needs it fails.
    """
    problems: list[str] = []
    handlers = set(bounded_context.feature_handlers().values())
    conversations = sorted(
        (one for one in handlers if issubclass(one, EntityConversation)),
        key=lambda one: one.__name__,
    )
    for conversation in conversations:
        if conversation.may is EntityConversation.may:
            problems.append(
                f"{bounded_context.name}.{conversation.__name__} does not override may: whoever reads the "
                "record writes and reads its internal notes"
            )
    if conversations and not any(issubclass(one, ConversationEvents) for one in handlers):
        problems.append(
            f"{bounded_context.name} holds conversations and registers no ConversationEvents: nobody "
            "follows them, nobody is told, and a screen streaming one never hears it changed"
        )
    heard = {
        dto
        for dto, handler in bounded_context.feature_handlers().items()
        if issubclass(handler, ConversationEvents) and issubclass(dto, MessageEvent)
    }
    if heard:
        for kind in _stored(bounded_context):
            recorded = getattr(kind, "event_class", None)
            if isinstance(recorded, type) and recorded not in heard:
                problems.append(
                    f"{bounded_context.name} keeps {kind.__name__}, which records {recorded.__name__} and no "
                    f"ConversationEvents hears it: say event_class = "
                    f"{' or '.join(sorted(one.__name__ for one in heard))}"
                )
        for event in sorted(heard, key=lambda one: one.__name__):
            if not issubclass(event, DeliverableEventMixin):
                problems.append(
                    f"{bounded_context.name} hears {event.__name__}, which is not deliverable: "
                    "publish_on_commit never hands it on — class "
                    f"{event.__name__}(DeliverableEventMixin, MessageEvent)"
                )
    repository = bounded_context.dynamic_dep_registry.get("repository")
    if not isinstance(repository, IRepository):
        return problems
    for kind in _stored(bounded_context):
        try:
            repository.search(
                kind, Criteria(pagination=Pagination(limit=1), count=CountMode.NONE)
            )
        except Exception as error:
            problems.append(
                f"{bounded_context.name} keeps {kind.__name__} in its repository, which does not read it "
                f"— map its table: {type(error).__name__}: {error}"
            )
    return problems
