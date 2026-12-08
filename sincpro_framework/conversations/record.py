"""The mark on a record that has a conversation."""

from typing import ClassVar


class ChatterMixin:
    """Names the message event of an entity. The conversation module reads it; the core does
    not know the mark.

        @dataclass(kw_only=True)
        class OrderMessage(Message, ShopEvent):
            name = "shop.order.v1.message"

        @dataclass
        class Order(ChatterMixin, Entity):
            messages = OrderMessage

    An entity without it has no conversation. One entity names one message event, stored in
    that context's event table.
    """

    messages: ClassVar[type | None] = None
    """The context's message event (`OrderMessage`). `None` until the entity sets it."""
