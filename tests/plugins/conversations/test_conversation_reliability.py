"""What holds when a broker delivers twice, late or out of order, and a provider fails: one
notification per person and event, each channel's delivery a row sent once its write committed and
moved only forward by the provider's receipts, what never went out sent again, a summary that
counts a late event without moving its last message, and a list that reads exactly the
conversations a person follows."""

from datetime import timedelta
from typing import Any

import pytest

from sincpro_framework.ddd.criteria import Criteria, Sort
from sincpro_framework.ddd.entity.entity_ref import EntityRef
from sincpro_framework.plugins.conversations import (
    Channel,
    ChannelDeliveries,
    ConversationSummary,
    Delivery,
    DeliveryStatus,
    MessageAction,
    MessageEvent,
    MessageNotFound,
    Notification,
    NotificationLevel,
    OutboundMessage,
    Receipt,
    RecordDelivery,
    ResendDeliveries,
    ResponseDeliveries,
    ResponseDelivery,
    Subscription,
    SubscriptionReason,
)
from sincpro_framework.plugins.conversations.adapters.in_memory_channel import InMemoryChannel
from sincpro_framework.plugins.conversations.services import notifying
from tests.plugins.conversations.shop import (
    CUSTOMER,
    EMAIL,
    STAFF,
    CommandChangeOrderMessage,
    CommandFollowOrder,
    CommandPostOrderMessage,
    CommandReadOrder,
    Order,
    QueryMyConversations,
    QueryMyInbox,
    ShopMessage,
    ShopMessageEvent,
    a_shop,
    call_as,
    delivered,
)


class ResponseShopDelivery(ResponseDelivery[Delivery]):
    pass


class CommandRecordShopDelivery(RecordDelivery[ResponseShopDelivery]):
    pass


class ResponseShopDeliveries(ResponseDeliveries[Delivery]):
    pass


class CommandResendShopDeliveries(ResendDeliveries[ResponseShopDeliveries]):
    pass


class FlakyChannel(Channel):
    """Down until told otherwise — what a provider that fails looks like."""

    def __init__(self) -> None:
        self.down = True
        self.sent: list[OutboundMessage] = []

    def send(self, outbound: OutboundMessage) -> Receipt:
        if self.down:
            raise ConnectionError("provider unreachable")
        self.sent.append(outbound)
        return Receipt(status=DeliveryStatus.SENT, external_id=f"p-{len(self.sent)}")


def _with_deliveries(bus: Any, channels: list[Channel]) -> None:
    @bus.feature([CommandRecordShopDelivery, CommandResendShopDeliveries])
    class ShopDeliveries(ChannelDeliveries):
        message_class = ShopMessage

        def channels(self) -> list[Channel]:
            return channels


def test_a_redelivery_tells_only_who_was_not_told_and_sends_what_stayed_queued(repository):
    """The process died after the notifications committed and before the email went out: the
    event delivered again makes no second notification and sends the queued email, once."""
    EMAIL.sent.clear()
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    call_as(bus, STAFF, CommandFollowOrder(id=order.id))
    call_as(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="Paid?"))
    event = repository.fetch_all(ShopMessageEvent, Criteria())[0]
    notifying.notify(  # what the dead process got to write: notifications and queued sends
        repository,
        event,
        Subscription,
        Notification,
        Delivery,
        lambda subscription: True,
        lambda subscription: [(EMAIL, f"{subscription.subscriber}@shop.test")],
    )
    assert EMAIL.sent == []

    delivered(bus, repository)
    delivered(bus, repository)

    told = repository.fetch_all(Notification, Criteria())
    deliveries = repository.fetch_all(Delivery, Criteria())
    assert [one.recipient for one in told] == ["ana"]
    assert [(one.status, one.attempts) for one in deliveries] == [(DeliveryStatus.SENT, 1)]
    assert [one.address for one in EMAIL.sent] == ["ana@shop.test"]


def test_a_receipt_moves_a_delivery_forward_and_never_back(repository):
    EMAIL.sent.clear()
    bus = a_shop(repository)
    _with_deliveries(bus, [EMAIL])
    order = Order(number="O-1")
    repository.save(order)
    call_as(bus, STAFF, CommandFollowOrder(id=order.id))
    call_as(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="Paid?"))
    delivered(bus, repository)
    sent = repository.fetch_all(Delivery, Criteria())[0]

    read: Any = bus(
        CommandRecordShopDelivery(
            channel="email", external_id=sent.external_id, status=DeliveryStatus.READ
        )
    )
    late: Any = bus(
        CommandRecordShopDelivery(
            channel="email", external_id=sent.external_id, status=DeliveryStatus.DELIVERED
        )
    )
    with pytest.raises(MessageNotFound):  # a receipt that outran its send: told again later
        bus(
            CommandRecordShopDelivery(
                channel="email", external_id="nobody", status=DeliveryStatus.READ
            )
        )
    by_key: Any = bus(
        CommandRecordShopDelivery(channel="email", key=sent.id, status=DeliveryStatus.READ)
    )

    assert read.delivery.status == DeliveryStatus.READ
    assert late.delivery.status == DeliveryStatus.READ
    assert by_key.delivery.id == sent.id


def test_what_failed_is_sent_again_once_the_provider_answers(repository):
    whatsapp = FlakyChannel()
    whatsapp.name = "whatsapp"  # type: ignore[misc]
    bus = a_shop(repository)
    _with_deliveries(bus, [whatsapp])
    for handler in bus.feature_handlers().values():
        if handler.__name__ == "ShopNotifications":
            handler.channels_for = lambda self, subscription, event: [
                (whatsapp, "+59170000000")
            ]
    order = Order(number="O-1")
    repository.save(order)
    call_as(bus, STAFF, CommandFollowOrder(id=order.id))
    call_as(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="Paid?"))
    delivered(bus, repository)
    failed = repository.fetch_all(Delivery, Criteria())[0]
    assert (failed.status, failed.detail) == (DeliveryStatus.FAILED, "provider unreachable")

    whatsapp.down = False
    resent: Any = bus(CommandResendShopDeliveries(older_than=timedelta(0)))

    again = repository.fetch_all(Delivery, Criteria())[0]
    assert [one.id for one in resent.deliveries] == [failed.id]
    assert (again.status, again.attempts, again.external_id) == (
        DeliveryStatus.SENT,
        2,
        "p-1",
    )
    assert [(one.body, one.key) for one in whatsapp.sent] == [("Paid?", failed.id)]


def test_a_follower_told_mentions_hears_only_what_names_them(repository):
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    call_as(
        bus,
        {"user_id": "eva"},
        CommandFollowOrder(id=order.id, level=NotificationLevel.MENTIONS),
    )
    call_as(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="Paid?"))
    call_as(
        bus,
        CUSTOMER,
        CommandPostOrderMessage(
            id=order.id, body="@eva look", mentions=[EntityRef("auth", "User", "eva")]
        ),
    )
    delivered(bus, repository)

    told = call_as(bus, {"user_id": "eva"}, QueryMyInbox())
    assert [one.excerpt for one in told.notifications] == ["@eva look"]
    level = {
        one.subscriber: one.level for one in repository.fetch_all(Subscription, Criteria())
    }
    assert level["eva"] == NotificationLevel.MENTIONS  # being named never changes her choice


def test_a_late_event_is_counted_without_moving_the_last_message(repository):
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    first = call_as(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="first")).message
    second = call_as(
        bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="second")
    ).message
    older, newer = repository.fetch_all(ShopMessageEvent, Criteria(order=Sort.parse("id")))

    bus(newer)
    bus(older)  # delivered after a newer one
    bus(older)  # and again

    summary = repository.fetch_all(ConversationSummary, Criteria())[0]
    assert (summary.messages, summary.last_message_id) == (2, second.id)
    assert summary.last_message_id != first.id


def test_the_list_reads_exactly_the_conversations_followed(repository):
    """luis follows order X; an invoice that happens to have the same key has a summary too:
    the list answers only the order — never a pair of a kind of record with an id of another.
    """
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    call_as(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="Paid?"))
    delivered(bus, repository)
    repository.save(
        ConversationSummary(
            subject_type="shop.Invoice", subject_id=order.id, messages=3, last_message_id="z"
        )
    )
    repository.save(
        Subscription(subject_type="shop.Invoice", subject_id="other", subscriber="luis")
    )

    listed = call_as(bus, CUSTOMER, QueryMyConversations()).conversations

    assert [(one.summary.subject_type, one.summary.subject_id) for one in listed] == [
        ("shop.Order", order.id)
    ]


def test_the_list_counts_unread_notifications_and_reading_the_conversation_clears_them(
    repository,
):
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    call_as(bus, STAFF, CommandFollowOrder(id=order.id))
    call_as(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="a"))
    last = call_as(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="b")).message
    delivered(bus, repository)

    before = call_as(bus, STAFF, QueryMyConversations()).conversations
    call_as(bus, STAFF, CommandReadOrder(id=order.id, last_read=last.id))
    after = call_as(bus, STAFF, QueryMyConversations()).conversations

    assert [(one.unread, one.notified, one.level) for one in before] == [
        (True, 2, NotificationLevel.ALL)
    ]
    assert [(one.unread, one.notified) for one in after] == [(False, 0)]
    assert call_as(bus, STAFF, QueryMyInbox(unread_only=True)).unread == 0


def test_an_in_memory_channel_answers_sent_with_an_id_of_its_own():
    channel = InMemoryChannel("sms")

    receipt = channel.send(OutboundMessage(channel="sms", recipient="ana", body="hi"))

    assert receipt.status == DeliveryStatus.SENT and receipt.external_id
    assert [one.body for one in channel.sent] == ["hi"]
    assert SubscriptionReason.MEMBER == "member"
    assert MessageEvent().thread_id == ""


def test_a_late_receipt_never_brings_back_a_failed_delivery_and_a_resend_s_id_stands():
    """A send failed; a `sent` the provider tells late is a receipt of the failed send, not a new
    one: it changes nothing. A send of our own takes the id it answers, so later receipts name
    the new send."""
    delivery = Delivery(channel="whatsapp", status=DeliveryStatus.SENT, external_id="p1")

    assert delivery.received(Receipt(status=DeliveryStatus.FAILED, detail="rejected"))
    assert not delivery.received(Receipt(status=DeliveryStatus.SENT, external_id="p1"))
    assert delivery.status == DeliveryStatus.FAILED

    delivery.sent(Receipt(status=DeliveryStatus.SENT, external_id="p2"))
    assert (delivery.status, delivery.external_id) == (DeliveryStatus.SENT, "p2")
    assert delivery.received(Receipt(status=DeliveryStatus.DELIVERED))


def test_a_delivery_is_claimed_before_it_is_sent_so_two_senders_send_once(repository):
    """The send after a commit and a resend race for one queued delivery: the first claims it,
    the second finds it gone out and sends nothing."""
    from sincpro_framework.plugins.conversations.services import delivering

    EMAIL.sent.clear()
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    call_as(bus, STAFF, CommandFollowOrder(id=order.id))
    call_as(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="Paid?"))
    event = repository.fetch_all(ShopMessageEvent, Criteria())[0]
    _, queued = notifying.notify(
        repository,
        event,
        Subscription,
        Notification,
        Delivery,
        lambda subscription: True,
        lambda subscription: [(EMAIL, f"{subscription.subscriber}@shop.test")],
    )

    first = delivering.send(repository, queued)
    second = delivering.send(repository, queued)

    assert (len(first), len(second)) == (1, 0)
    assert len(EMAIL.sent) == 1


def test_a_resend_hands_over_at_most_its_limit_and_gives_up_after_its_attempts(repository):
    whatsapp = FlakyChannel()
    whatsapp.name = "whatsapp"  # type: ignore[misc]
    bus = a_shop(repository)
    _with_deliveries(bus, [whatsapp])
    for handler in bus.feature_handlers().values():
        if handler.__name__ == "ShopNotifications":
            handler.channels_for = lambda self, subscription, event: [
                (whatsapp, "+59170000000")
            ]
    order = Order(number="O-1")
    repository.save(order)
    for person in ("ana", "eva", "rosa"):
        call_as(bus, {"user_id": person}, CommandFollowOrder(id=order.id))
    call_as(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="Paid?"))
    delivered(bus, repository)

    two: Any = bus(CommandResendShopDeliveries(older_than=timedelta(0), limit=2))
    capped: Any = bus(
        CommandResendShopDeliveries(older_than=timedelta(0), limit=10, max_attempts=2)
    )

    assert len(two.deliveries) == 2  # still down: failed again, each tried twice now
    assert [one.attempts for one in capped.deliveries] == [2]  # the third one's second try
    after: Any = bus(CommandResendShopDeliveries(older_than=timedelta(0), max_attempts=2))
    assert after.deliveries == []  # every one tried twice: given up


def test_a_message_deleted_before_its_event_is_delivered_again_tells_nobody(repository):
    EMAIL.sent.clear()
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    call_as(bus, STAFF, CommandFollowOrder(id=order.id))
    posted = call_as(
        bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="My card is 4111")
    ).message
    call_as(
        bus,
        CUSTOMER,
        CommandChangeOrderMessage(
            id=order.id, message_id=posted.id, action=MessageAction.REDACT
        ),
    )

    delivered(bus, repository)

    assert EMAIL.sent == []
    assert call_as(bus, STAFF, QueryMyInbox()).notifications == []


def test_the_old_channel_keyword_is_refused_by_name():
    from sincpro_framework.context import store_context_in
    from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
    from sincpro_framework.data_layer.store.adapters.notice_channels import (
        InMemoryNoticeChannel,
    )

    with pytest.raises(Exception, match="notice_channel="):
        store_context_in(InMemoryKeyValue(), notices=InMemoryNoticeChannel())  # type: ignore[arg-type]
