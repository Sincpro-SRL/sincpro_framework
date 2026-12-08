"""The mark on a record that has a conversation, and the act of posting on it."""

import dataclasses
from typing import ClassVar, cast

from sincpro_framework.conversations.message import (
    Message,
    attachment_limit,
    body_limit,
    carried,
    link_limit,
    messages_of,
    spoken,
)
from sincpro_framework.ddd.events.domain_event import DomainEvent
from sincpro_framework.ddd.exceptions import InvalidValue, ProgrammingError


class ChatterMixin:
    """Names the message event of an entity, and posts one on a record.

        @dataclass(kw_only=True)
        class OrderMessage(Message, ShopEvent):
            name = "shop.order.v1.message"

        @dataclass
        class Order(ChatterMixin, Entity):
            messages = OrderMessage

        order.post(OrderMessage(body="I paid"))

    An entity without `messages` has no conversation. One entity names one message event.
    Posting records the event on the record. It does not store it and it does not move the
    record's version: a message is not a change of the record. The write stores the event,
    and a repository that publishes on commit hands on a message that is also deliverable.
    A Feature of that event is the handler.
    """

    messages: ClassVar[type | None] = None
    """The context's message event (`OrderMessage`). `None` until the entity sets it."""

    def post(self, message: Message) -> DomainEvent:
        """Records `message` on this record and returns the stamped event.

            order.post(OrderMessage(body="I paid"))
                ->  OrderMessage(entity_type="Order", entity_id=order.id, …)

        1. The event is this entity's `messages` class. Another class is refused.
        2. The texts, the files and the links are checked, the same way the door checks them.
        3. `has_attachments` follows the files.
        Final: `record` of that message, held with the record until a write pulls it.

        Storing and publishing are not this method's. A message a handler should hear also
        extends `DeliverableEventMixin`. The repository that saves it, built with
        `publish_on_commit`, hands it to the publisher once the write committed, and
        `@bus.feature(OrderMessage)` is the handler. A message that is not deliverable is
        stored and not published.
        """
        event_cls = messages_of(type(self))
        if not isinstance(message, event_cls):
            raise ProgrammingError(
                f"{type(self).__name__} posts {event_cls.__name__}, "
                f"not {type(message).__name__}"
            )
        attachments = carried(message.attachments, attachment_limit(event_cls))
        body, html, markdown = spoken(
            message.body,
            message.html,
            message.markdown,
            body_limit(event_cls),
            len(attachments),
        )
        if len(message.links) > link_limit(event_cls):
            raise InvalidValue(
                f"A message links at most {link_limit(event_cls)} records.", field="links"
            )
        prepared = dataclasses.replace(
            message,
            body=body,
            html=html,
            markdown=markdown,
            attachments=attachments,
            has_attachments=bool(attachments),
        )
        return cast(DomainEvent, getattr(self, "record")(cast(DomainEvent, prepared)))
