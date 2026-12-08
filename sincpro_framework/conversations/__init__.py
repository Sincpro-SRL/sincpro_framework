"""A record's conversation, as its own module: the service, the doors, and the channel.

The message itself stays an event. `Message` is the abstract one — a context's event inherits
it and the context's event table stores it, which is what holds millions of facts. This
package is the tool around that fact. A project that never imports it has no conversation,
and the bus does not load it.

    from sincpro_framework.conversations import Chatter, Conversation, PostMessage

    class OrderMessage(Message, ShopEvent):
        name = "shop.order.v1.message"

    class Order(ChatterMixin, Entity):
        messages = OrderMessage

    @shop.feature([CommandPostOrder, QueryOrderConversation])
    class OrderChatter(Chatter[Order]):
        def include_notes(self, dto):
            return self.staff()

`channel` is the port. `EventLog` is the event table. A Slack or Discord adapter is a project
writing the same three operations — this package does not speak to them.
"""

from sincpro_framework.conversations.channel import Channel, EventLog
from sincpro_framework.conversations.commands import Conversation, GetMessage, PostMessage
from sincpro_framework.conversations.service import Chatter
from sincpro_framework.ddd.events.mixins.message import Message, MessageMedia

__all__ = [
    "Channel",
    "Chatter",
    "Conversation",
    "EventLog",
    "GetMessage",
    "Message",
    "MessageMedia",
    "PostMessage",
]
