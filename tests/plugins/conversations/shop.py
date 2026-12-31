"""The shop every conversation test talks in: an order with its events, the shop's own message
class mapped to its tables, every conversation table, and a bus that answers a record's
conversation, tells its followers, keeps an inbox and a list of conversations."""

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Column, Text
from sqlalchemy.orm import registry

from sincpro_framework import BoundedContext
from sincpro_framework.data_layer.orm import (
    Repository,
    map_aggregates,
    map_events,
    template_table,
)
from sincpro_framework.ddd import DomainEvent, Entity
from sincpro_framework.ddd.criteria import Criteria, Sort
from sincpro_framework.ddd.events import DeliverableEventMixin
from sincpro_framework.ddd.stored_file import StoredFile
from sincpro_framework.plugins.conversations import (
    ChangeChatMembers,
    ChangeMessage,
    Channel,
    Chat,
    ChatAnswer,
    ChatConversation,
    ChatDirectory,
    ChatList,
    ConversationEvents,
    ConversationList,
    ConversationListing,
    ConversationSummary,
    Delivery,
    EditChat,
    EditMessage,
    EntityConversation,
    FollowConversation,
    Inbox,
    MarkConversationRead,
    MarkNotificationsRead,
    Message,
    MessageAction,
    MessageAnswer,
    MessageEvent,
    MessageRevisions,
    Notification,
    NotificationInbox,
    OpenChat,
    OpenDirectChat,
    PostMessage,
    ReactToMessage,
    ReadMarker,
    ReceiveMessage,
    ResponseChats,
    ResponseConversations,
    ResponseFollow,
    ResponseInbox,
    ResponseNotificationsRead,
    ResponseReadMarker,
    ResponseRevisions,
    ResponseTimeline,
    Subscription,
    Timeline,
)
from sincpro_framework.plugins.conversations.adapters.in_memory_channel import InMemoryChannel
from sincpro_framework.plugins.conversations.adapters.tables import (
    chat_table,
    delivery_table,
    message_event_table,
    message_table,
    notification_table,
    read_marker_table,
    subscription_table,
    summary_table,
)


@dataclass(kw_only=True)
class ShopEvent(DomainEvent):
    name = "tests.plugins.conversations.shop.v1.event"


@dataclass(kw_only=True)
class OrderPaid(ShopEvent):
    name = "tests.plugins.conversations.shop.v1.order_paid"
    amount: int = 0


@dataclass(kw_only=True)
class Shipped(DeliverableEventMixin, ShopEvent):
    name = "tests.plugins.conversations.shop.v1.shipped"


@dataclass
class Order(Entity):
    number: str = ""


@dataclass(kw_only=True)
class ShopMessageEvent(DeliverableEventMixin, MessageEvent):
    name = "tests.plugins.conversations.shop.v1.message"


@dataclass(kw_only=True)
class ShopMessage(Message):
    event_class = ShopMessageEvent
    priority: str = ""


shop_registry = registry()
metadata = shop_registry.metadata
map_aggregates(
    shop_registry,
    {
        Order: template_table.entity_table("cv_order", metadata, Column("number", Text)),
        ShopMessage: message_table(
            "cv_shop_messages", metadata, Column("priority", Text, nullable=False, default="")
        ),
    },
)
map_aggregates(
    shop_registry,
    {
        Subscription: subscription_table("cv_subscriptions", metadata),
        Notification: notification_table("cv_notifications", metadata),
        ReadMarker: read_marker_table("cv_read_markers", metadata),
        ConversationSummary: summary_table("cv_summaries", metadata),
        Delivery: delivery_table("cv_deliveries", metadata),
        Chat: chat_table("cv_chats", metadata),
    },
)
map_events(shop_registry, ShopEvent, template_table.event_table("cv_shop_events", metadata))
map_events(
    shop_registry, ShopMessageEvent, message_event_table("cv_shop_message_events", metadata)
)


class ResponseShopMessage(MessageAnswer[ShopMessage]):
    pass


class ResponseOrderTimeline(ResponseTimeline[ShopMessage, ShopEvent]):
    pass


class ResponseShopRevisions(ResponseRevisions[ShopMessage, ShopMessageEvent]):
    pass


class CommandPostOrderMessage(PostMessage[Order, ResponseShopMessage]):
    priority: str = ""


class CommandEditOrderMessage(EditMessage[Order, ResponseShopMessage]):
    pass


class CommandChangeOrderMessage(ChangeMessage[Order, ResponseShopMessage]):
    pass


class CommandReactToOrderMessage(ReactToMessage[Order, ResponseShopMessage]):
    pass


class QueryOrderTimeline(Timeline[Order, ResponseOrderTimeline]):
    pass


class CommandReceiveOrderMessage(ReceiveMessage[Order, ResponseShopMessage]):
    pass


class QueryOrderMessageRevisions(MessageRevisions[Order, ResponseShopRevisions]):
    pass


class CommandFollowOrder(FollowConversation[Order, ResponseFollow[Subscription]]):
    pass


class CommandReadOrder(MarkConversationRead[Order, ResponseReadMarker[ReadMarker]]):
    pass


class ResponseMyInbox(ResponseInbox[Notification]):
    pass


class QueryMyInbox(Inbox[ResponseMyInbox]):
    pass


class CommandReadMyNotifications(MarkNotificationsRead[ResponseNotificationsRead]):
    pass


class ResponseMyConversations(ResponseConversations[ConversationSummary]):
    pass


class QueryMyConversations(ConversationList[ResponseMyConversations]):
    pass


DISCARDED: list[str] = []
EMAIL = InMemoryChannel("email")
STAFF = {"user_id": "ana", "staff": True}
CUSTOMER = {"user_id": "luis"}


def a_shop(repository: Repository) -> BoundedContext:
    bus = BoundedContext("shop", log_after_execution=False)
    bus.add_dependency("repository", repository)

    @bus.feature(
        [
            CommandPostOrderMessage,
            CommandEditOrderMessage,
            CommandChangeOrderMessage,
            CommandReactToOrderMessage,
            QueryOrderTimeline,
            QueryOrderMessageRevisions,
            CommandFollowOrder,
            CommandReadOrder,
            CommandReceiveOrderMessage,
        ]
    )
    class OrderConversation(EntityConversation[Order]):
        def may(self, action, message, dto) -> bool:
            if action in (MessageAction.POST_INTERNAL, MessageAction.READ_INTERNAL):
                return bool(self.context.get("staff"))
            if action is MessageAction.RECEIVE:
                return self.viewer().endswith("-webhook")
            return super().may(action, message, dto)

        def actor_display(self, dto) -> str:
            return {"ana": "Ana", "luis": "Luis"}.get(self.viewer(), "")

        def attachments_of(self, dto) -> list[StoredFile]:
            return [
                StoredFile(key=one, name=one, content_type="text/plain", size=1)
                for one in dto.files
            ]

        def discard_attachments(self, files, dto) -> None:
            DISCARDED.extend(one.key for one in files)

    @bus.feature([ShopMessageEvent])
    class ShopNotifications(ConversationEvents):
        summary_class = ConversationSummary
        message_class = ShopMessage

        def answers(self, event) -> bool:
            return event.actor == "ana"

        def receives(self, subscription, event) -> bool:
            return not event.internal or subscription.subscriber == "ana"

        def channels_for(self, subscription, event) -> list[tuple[Channel, str]]:
            return [(EMAIL, f"{subscription.subscriber}@shop.test")]

    @bus.feature([QueryMyInbox, CommandReadMyNotifications])
    class MyInbox(NotificationInbox):
        pass

    @bus.feature([QueryMyConversations])
    class MyConversations(ConversationListing):
        pass

    return bus


def delivered(bus: BoundedContext, repository: Repository, after: str = "") -> None:
    """What a subscriber gets once the messages are committed: each event, in order."""
    for one in repository.fetch_all(ShopMessageEvent, Criteria(order=Sort.parse("id"))):
        if one.id > after:
            bus(one)


def call_as(bus: BoundedContext, who: dict[str, Any], dto: Any) -> Any:
    with bus.context(who):
        return bus(dto)


class ResponseChat(ChatAnswer[Chat]):
    pass


class CommandOpenChat(OpenChat[Chat, ResponseChat]):
    pass


class CommandOpenDirectChat(OpenDirectChat[Chat, ResponseChat]):
    pass


class CommandChangeChatMembers(ChangeChatMembers[Chat, ResponseChat]):
    pass


class CommandEditChat(EditChat[Chat, ResponseChat]):
    pass


class ResponseMyChats(ResponseChats[Chat, ConversationSummary]):
    pass


class QueryMyChats(ChatList[Chat, ResponseMyChats]):
    pass


class ResponseChatTimeline(ResponseTimeline[ShopMessage, None]):
    pass


class CommandPostChatMessage(PostMessage[Chat, ResponseShopMessage]):
    pass


class CommandEditChatMessage(EditMessage[Chat, ResponseShopMessage]):
    pass


class QueryChatTimeline(Timeline[Chat, ResponseChatTimeline]):
    pass


class CommandReadChat(MarkConversationRead[Chat, ResponseReadMarker[ReadMarker]]):
    pass


class CommandFollowChat(FollowConversation[Chat, ResponseFollow[Subscription]]):
    pass


class CommandReceiveChatMessage(ReceiveMessage[Chat, ResponseShopMessage]):
    pass


def with_chats(bus: BoundedContext) -> BoundedContext:
    """The shop's bus with chats: opened, joined, listed — and each chat's conversation, said in
    the shop's own messages and told by the shop's subscriber."""

    @bus.feature(
        [
            CommandOpenChat,
            CommandOpenDirectChat,
            CommandChangeChatMembers,
            CommandEditChat,
            QueryMyChats,
        ]
    )
    class Chats(ChatDirectory[Chat]):
        pass

    @bus.feature(
        [
            CommandPostChatMessage,
            CommandEditChatMessage,
            QueryChatTimeline,
            CommandReadChat,
            CommandFollowChat,
            CommandReceiveChatMessage,
        ]
    )
    class ChatMessages(ChatConversation[Chat]):
        pass

    return bus
