"""Threads: replies under one message, one level deep — counted on their root in the main
timeline, read apart with their root, and told to the thread's participants (the root's author,
whoever replied, whoever a reply names) instead of every follower; the record's summary moves
only with the main timeline."""

import pytest

from sincpro_framework.ddd.criteria import Criteria
from sincpro_framework.ddd.entity.entity_ref import EntityRef
from sincpro_framework.exceptions import ClientError
from sincpro_framework.plugins.conversations import ConversationSummary, NotificationLevel
from tests.plugins.conversations.shop import (
    CUSTOMER,
    STAFF,
    CommandFollowOrder,
    CommandPostOrderMessage,
    Order,
    QueryMyInbox,
    QueryOrderTimeline,
    a_shop,
    call_as,
    delivered,
)

EVA = {"user_id": "eva"}


def test_replies_are_counted_on_their_root_and_read_apart_with_it(repository):
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    root = call_as(
        bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="¿Factura?")
    ).message
    other = call_as(
        bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="¿Envío?")
    ).message
    first = call_as(
        bus, STAFF, CommandPostOrderMessage(id=order.id, body="Sí, hoy", thread_id=root.id)
    ).message
    second = call_as(
        bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="Gracias", thread_id=root.id)
    ).message

    main = call_as(bus, CUSTOMER, QueryOrderTimeline(id=order.id, include_events=False))
    thread = call_as(bus, CUSTOMER, QueryOrderTimeline(id=order.id, thread_id=root.id))

    assert [(one.message.id, one.replies) for one in main.entries] == [
        (other.id, 0),
        (root.id, 2),
    ]
    assert [one.message.id for one in thread.entries] == [second.id, first.id]
    assert thread.root is not None and thread.root.id == root.id
    assert main.root is None


def test_a_thread_is_one_level_deep_and_its_root_is_of_the_record(repository):
    bus = a_shop(repository)
    order, another = Order(number="O-1"), Order(number="O-2")
    repository.save(order)
    repository.save(another)
    root = call_as(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="a")).message
    reply = call_as(
        bus, STAFF, CommandPostOrderMessage(id=order.id, body="b", thread_id=root.id)
    ).message

    with pytest.raises(ClientError, match="one level deep"):
        call_as(
            bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="c", thread_id=reply.id)
        )
    with pytest.raises(ClientError):
        call_as(
            bus, CUSTOMER, CommandPostOrderMessage(id=another.id, body="d", thread_id=root.id)
        )


def test_a_reply_tells_the_thread_s_participants_and_the_summary_moves_with_the_main_timeline(
    repository,
):
    """luis asked, ana answered in the thread; eva follows the order and took no part: the
    reply tells luis, not eva — unless it names her. The summary still says luis's question
    waits: a reply in a thread is not the conversation's."""
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    call_as(bus, EVA, CommandFollowOrder(id=order.id, level=NotificationLevel.ALL))
    root = call_as(
        bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="¿Factura?")
    ).message
    call_as(bus, STAFF, CommandPostOrderMessage(id=order.id, body="Hoy", thread_id=root.id))
    call_as(
        bus,
        STAFF,
        CommandPostOrderMessage(
            id=order.id,
            body="@eva mírala",
            thread_id=root.id,
            mentions=[EntityRef("auth", "User", "eva")],
        ),
    )
    delivered(bus, repository)

    luis = [one.excerpt for one in call_as(bus, CUSTOMER, QueryMyInbox()).notifications]
    eva = [one.excerpt for one in call_as(bus, EVA, QueryMyInbox()).notifications]
    assert sorted(luis) == ["@eva mírala", "Hoy"]
    assert eva == ["@eva mírala", "¿Factura?"]
    assert all(
        one.thread_id == root.id
        for one in call_as(bus, CUSTOMER, QueryMyInbox()).notifications
    )

    (summary,) = repository.fetch_all(ConversationSummary, Criteria())
    assert (summary.messages, summary.last_message_id) == (1, root.id)
