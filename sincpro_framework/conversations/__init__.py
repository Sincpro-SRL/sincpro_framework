"""A record's conversation: the core, the service, and the ports.

The message is an event of its context (`Message`). This package is the tool around it. A
project that never imports it has no conversation. The names load on first use, so importing
an event — which mentions `Message` — does not load the service.

    from sincpro_framework.conversations import Chatter, Conversation, PostMessage

    class OrderMessage(Message, ShopEvent):
        name = "shop.order.v1.message"

    class Order(ChatterMixin, Entity):
        messages = OrderMessage

    @shop.feature([CommandPostOrder, QueryOrderConversation])
    class OrderChatter(Chatter[Order]):
        def author(self, dto):
            return Author(id=self.user_id(), name=self.user_name())

        def store(self):
            return CachedStore(EventLog(self.reads_from()))

`MessageStore` is where messages are kept. `EventLog` is the event table. `CachedStore`
remembers a fetch by id. A Slack or Discord adapter is a project writing `append`, `query`
and `fetch`.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sincpro_framework.conversations.commands import Conversation, GetMessage, PostMessage
    from sincpro_framework.conversations.filters import (
        by_author,
        since,
        thread,
        with_attachments,
    )
    from sincpro_framework.conversations.message import Attachment, Author, Message
    from sincpro_framework.conversations.service import Chatter
    from sincpro_framework.conversations.store import CachedStore, EventLog, MessageStore

__all__ = [
    "Attachment",
    "Author",
    "CachedStore",
    "Chatter",
    "Conversation",
    "EventLog",
    "GetMessage",
    "Message",
    "MessageStore",
    "PostMessage",
    "by_author",
    "since",
    "thread",
    "with_attachments",
]

_MODULES = {
    "Conversation": "sincpro_framework.conversations.commands",
    "GetMessage": "sincpro_framework.conversations.commands",
    "PostMessage": "sincpro_framework.conversations.commands",
    "by_author": "sincpro_framework.conversations.filters",
    "since": "sincpro_framework.conversations.filters",
    "thread": "sincpro_framework.conversations.filters",
    "with_attachments": "sincpro_framework.conversations.filters",
    "Attachment": "sincpro_framework.conversations.message",
    "Author": "sincpro_framework.conversations.message",
    "Message": "sincpro_framework.conversations.message",
    "Chatter": "sincpro_framework.conversations.service",
    "CachedStore": "sincpro_framework.conversations.store",
    "EventLog": "sincpro_framework.conversations.store",
    "MessageStore": "sincpro_framework.conversations.store",
}


def __getattr__(name: str) -> object:
    """One public name, loaded from the module that defines it."""
    module = _MODULES.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    return getattr(import_module(module), name)
