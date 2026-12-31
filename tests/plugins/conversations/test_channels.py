"""A conversation that reaches people beyond the application — the core of a WhatsApp service: the
customer follows the order through a channel; what the staff write goes out as a delivery once
committed; what the customer answers comes back through the provider's webhook, once however many
times it is called; the provider's receipts move each delivery forward. And more reactions hang
on the message event from another bounded context — a bot that answers —, without touching the
conversation."""

from typing import Any

import pytest

from sincpro_framework import BoundedContext, Feature
from sincpro_framework.ddd.criteria import Criteria
from sincpro_framework.event_driven import Publisher, Subscriber
from sincpro_framework.event_driven.adapters.sync_queue import SyncQueue
from sincpro_framework.plugins.conversations import (
    Channel,
    ChannelDeliveries,
    Delivery,
    DeliveryStatus,
    MessageChange,
    MessageRefused,
    NotificationLevel,
    OutboundMessage,
    Receipt,
    RecordDelivery,
    ResponseDelivery,
    Subscription,
)
from tests.plugins.conversations.shop import (
    STAFF,
    CommandPostOrderMessage,
    CommandReceiveOrderMessage,
    Order,
    QueryMyInbox,
    QueryOrderTimeline,
    ShopMessage,
    ShopMessageEvent,
    a_shop,
    call_as,
    delivered,
)

WEBHOOK = {"user_id": "whatsapp-webhook"}


class WhatsApp(Channel):
    name = "whatsapp"

    def __init__(self) -> None:
        self.sent: list[OutboundMessage] = []

    def send(self, outbound: OutboundMessage) -> Receipt:
        self.sent.append(outbound)
        return Receipt(status=DeliveryStatus.SENT, external_id=f"wamid.out.{len(self.sent)}")


class ResponseShopDelivery(ResponseDelivery[Delivery]):
    pass


class CommandRecordShopDelivery(RecordDelivery[ResponseShopDelivery]):
    pass


def _bridge(repository: Any, whatsapp: WhatsApp) -> BoundedContext:
    """The shop, with the customer reached on WhatsApp: a follower whose id is a contact's."""
    bus = a_shop(repository)
    for handler in bus.feature_handlers().values():
        if handler.__name__ == "ShopNotifications":
            handler.channels_for = lambda self, subscription, event: (
                [(whatsapp, "+59170000007")]
                if subscription.subscriber.startswith("contact:")
                else []
            )

    @bus.feature([CommandRecordShopDelivery])
    class ShopDeliveries(ChannelDeliveries):
        message_class = ShopMessage

    return bus


def test_a_whatsapp_conversation_goes_out_comes_back_once_and_its_receipts_move_forward(
    repository,
):
    whatsapp = WhatsApp()
    bus = _bridge(repository, whatsapp)
    order = Order(number="O-7")
    repository.save(order)
    repository.save(
        Subscription(
            subject_type="shop.Order",
            subject_id=order.id,
            subscriber="contact:7",
            level=NotificationLevel.ALL,
        )
    )

    call_as(bus, STAFF, CommandPostOrderMessage(id=order.id, body="Tu pedido salió hoy"))
    delivered(bus, repository)
    assert [(one.address, one.body) for one in whatsapp.sent] == [
        ("+59170000007", "Tu pedido salió hoy")
    ]

    reply = CommandReceiveOrderMessage(
        id=order.id,
        channel="whatsapp",
        external_id="wamid.in.1",
        author="contact:7",
        author_display="María",
        body="¡Gracias!",
    )
    first = call_as(bus, WEBHOOK, reply)
    again = call_as(bus, WEBHOOK, reply)  # the provider calls its webhook again
    delivered(bus, repository, after=_last_event_id(repository, before=first.message.id))

    assert first.message.id == again.message.id
    timeline = call_as(bus, STAFF, QueryOrderTimeline(id=order.id, include_events=False))
    assert [(one.message.body, one.message.channel) for one in timeline.entries] == [
        ("¡Gracias!", "whatsapp"),
        ("Tu pedido salió hoy", "app"),
    ]
    told = [one.excerpt for one in call_as(bus, STAFF, QueryMyInbox()).notifications]
    assert told == ["¡Gracias!"]
    assert len(whatsapp.sent) == 1  # her own message is never sent back to her

    receipt = bus(
        CommandRecordShopDelivery(
            channel="whatsapp", external_id="wamid.out.1", status=DeliveryStatus.READ
        ),
        ResponseShopDelivery,
    )
    assert receipt.delivery is not None and receipt.delivery.status == DeliveryStatus.READ


def _last_event_id(repository: Any, before: str) -> str:
    """The id of the last message event before the message `before` was received."""
    earlier = [
        one.id
        for one in repository.fetch_all(ShopMessageEvent, Criteria())
        if one.entity_id != before
    ]
    return max(earlier, default="")


def test_a_conversation_that_takes_no_channel_refuses_what_a_webhook_brings(repository):
    bus = a_shop(repository)
    for handler in bus.feature_handlers().values():
        if handler.__name__ == "OrderConversation":
            original = handler.may
            handler.may = lambda self, action, message, dto: (
                action.value != "receive" and original(self, action, message, dto)
            )
    order = Order(number="O-8")
    repository.save(order)

    with pytest.raises(MessageRefused):
        call_as(
            bus,
            WEBHOOK,
            CommandReceiveOrderMessage(
                id=order.id, channel="email", external_id="m1", author="x", body="hola"
            ),
        )


def test_another_context_hangs_a_bot_on_the_message_event(repository):
    """The message event is the decoupled API: a bot in its own bounded context hears every post
    through the same Subscriber, and answers through the shop's own use case."""
    shop = a_shop(repository)
    bots = BoundedContext("bots", log_after_execution=False)
    answered: list[str] = []

    @bots.feature([ShopMessageEvent])
    class AnswerShipping(Feature):
        def execute(self, dto: ShopMessageEvent) -> None:
            if dto.change == MessageChange.POSTED and "envío" in dto.body:
                with shop.context({"user_id": "bot"}):
                    shop(
                        CommandPostOrderMessage(
                            id=dto.subject_id, body="El envío tarda 48 horas"
                        )
                    )
                answered.append(dto.entity_id)

    publisher = Publisher(SyncQueue(Subscriber(shop, bots)))
    order = Order(number="O-9")
    repository.save(order)
    posted = call_as(
        shop, {"user_id": "luis"}, CommandPostOrderMessage(id=order.id, body="¿Y el envío?")
    )
    publisher.publish(repository.fetch_all(ShopMessageEvent, Criteria())[0])

    timeline = call_as(
        shop, {"user_id": "luis"}, QueryOrderTimeline(id=order.id, include_events=False)
    )
    assert answered == [posted.message.id]
    assert [one.message.body for one in timeline.entries] == [
        "El envío tarda 48 horas",
        "¿Y el envío?",
    ]


def test_a_retried_webhook_keeps_the_files_its_message_holds(repository):
    from tests.plugins.conversations.shop import DISCARDED

    bus = a_shop(repository)
    order = Order(number="O-10")
    repository.save(order)
    brought = CommandReceiveOrderMessage(
        id=order.id,
        channel="whatsapp",
        external_id="wamid.in.9",
        author="contact:7",
        body="la factura",
        files=["uploads/factura.pdf"],
    )

    call_as(bus, WEBHOOK, brought)
    again = call_as(bus, WEBHOOK, brought)

    assert [one.key for one in again.message.files] == ["uploads/factura.pdf"]
    assert "uploads/factura.pdf" not in DISCARDED


def test_a_provider_id_is_taken_once_even_when_two_webhooks_race(repository):
    """The database holds one message per conversation and provider id: a second insert that
    raced past the first read collides, and is answered the message already there."""
    from sincpro_framework.plugins.conversations.messages.content import MessageContent
    from sincpro_framework.plugins.conversations.services import receiving

    order = Order(number="O-11")
    repository.save(order)
    subject = ("shop.Order", order.id)
    first, _ = receiving.receive(
        repository,
        ShopMessage,
        subject,
        "whatsapp",
        "wamid.race",
        ("contact:7", ""),
        MessageContent(body="uno"),
        {},
    )
    raced = ShopMessage(
        subject_type=subject[0],
        subject_id=subject[1],
        author="contact:7",
        channel="whatsapp",
        external_id="wamid.race",
        body="uno",
    )
    raced.post()

    from sincpro_framework.ddd.exceptions import DuplicateAggregate

    with pytest.raises(DuplicateAggregate):
        repository.save(raced)  # what the second webhook's insert meets
    plain = ShopMessage(
        subject_type=subject[0], subject_id=subject[1], author="ana", body="a"
    )
    plain.post()
    repository.save(plain)  # ordinary posts carry no provider id: never in the way
    assert first.external_id == "wamid.race"
