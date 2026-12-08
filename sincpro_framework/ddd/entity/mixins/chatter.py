"""An entity people write on: one conversation, the context's own message event."""

from typing import ClassVar


class ChatterMixin:
    """Marks an entity whose record carries a conversation, and names its message event.

        @dataclass(kw_only=True)
        class OrderMessage(MessageEventMixin, ShopEvent):
            name = "shop.order.v1.message"

        @dataclass
        class Order(ChatterMixin, Entity):
            messages = OrderMessage
            title: str = ""

    Optional. An entity without it has no conversation, and posting on it is refused. One
    entity names one message event — the facts of its context stay in that context's event
    table, which is what a page of this record reads. It is not a chat across the process.
    """

    messages: ClassVar[type | None] = None
    """The context's message event (`OrderMessage`). `None` until the entity sets it."""
