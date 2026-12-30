"""A message told to everybody who follows its conversation, and a chat's people let in and out:
written together, however many they are, and still one by one for whoever another call got to
first."""

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import event as engine_event

from sincpro_framework.ddd.criteria import Criteria, Sort
from sincpro_framework.plugins.conversations import (
    Delivery,
    DeliveryStatus,
    Notification,
    Subscription,
    SubscriptionReason,
)
from sincpro_framework.plugins.conversations.adapters.in_memory_channel import InMemoryChannel
from sincpro_framework.plugins.conversations.services import chats, delivering, notifying
from sincpro_framework.plugins.conversations.services.committed import saved_apart
from tests.plugins.conversations.shop import (
    CommandChangeChatMembers,
    CommandOpenChat,
    Order,
    ShopMessage,
    ShopMessageEvent,
    a_shop,
    call_as,
    with_chats,
)

ANA = {"user_id": "ana"}


@contextmanager
def statements(repository: Any) -> Generator[list[str]]:
    """Every statement that reaches the database meanwhile, without its savepoints."""
    seen: list[str] = []

    def executed(connection, cursor, statement, *_):
        if "SAVEPOINT" not in statement:
            seen.append(statement)

    engine_event.listen(repository.database.engine, "before_cursor_execute", executed)
    try:
        yield seen
    finally:
        engine_event.remove(repository.database.engine, "before_cursor_execute", executed)


def writes(seen: list[str]) -> list[str]:
    return [one for one in seen if one.lstrip().upper().startswith(("INSERT", "UPDATE"))]


def followed_by(repository: Any, people: list[str]) -> ShopMessageEvent:
    """A message said by a customer in the conversation of an order `people` follow."""
    order = Order(number="O-1")
    repository.save(order)
    repository.save(
        [
            Subscription(subject_type="shop.Order", subject_id=order.id, subscriber=person)
            for person in ["customer", *people]
        ]
    )
    return ShopMessageEvent(
        entity_id="m-1",
        subject_type="shop.Order",
        subject_id=order.id,
        actor="customer",
        body="Paid?",
    )


def told(repository: Any, said: ShopMessageEvent, receives: Any, channels_for: Any) -> Any:
    return notifying.notify(
        repository, said, Subscription, Notification, Delivery, receives, channels_for
    )


def test_a_message_is_told_to_everybody_in_one_insert(repository):
    said = followed_by(repository, [f"person {place:02}" for place in range(40)])
    email = InMemoryChannel("email")

    with statements(repository) as seen, repository.context() as unit:
        made, queued = told(
            unit, said, lambda one: True, lambda one: [(email, f"{one.subscriber}@shop.test")]
        )

    assert len(made) == len(queued) == 40
    assert len(writes(seen)) == 2  # the notifications, and their deliveries
    assert len(seen) < 10


@pytest.mark.parametrize("in_a_unit", [True, False], ids=["in a unit", "saved on its own"])
def test_who_another_delivery_of_the_event_told_first_is_left_out(
    repository, monkeypatch: pytest.MonkeyPatch, in_a_unit: bool
):
    """A broker delivers twice: between what this one read and what it saves, the other one told
    beatriz, and queued what carlos is sent."""
    first = {Notification: "beatriz", Delivery: "carlos"}

    def after_the_other_one[T: (Notification, Delivery)](
        store: Any, records: list[T]
    ) -> list[T]:
        for one in records:
            if one.recipient == first[type(one)]:
                store.save(replace(one, id=f"the other's {one.recipient}"))
        return saved_apart(store, records)

    said = followed_by(repository, ["ana", "beatriz", "carlos", "diana"])
    email = InMemoryChannel("email")
    monkeypatch.setattr(notifying, "saved_apart", after_the_other_one)

    def tell(store: Any) -> Any:
        return told(
            store,
            said,
            lambda one: True,
            lambda one: [(email, f"{one.subscriber}@shop.test")],
        )

    if in_a_unit:
        with repository.context() as unit:
            made, queued = tell(unit)
            unit.save(Order(number="O-2"))  # the unit goes on
    else:
        made, queued = tell(repository)
    delivering.send(repository, queued)

    by_person = Criteria(order=Sort.parse("recipient"))
    assert sorted(one.recipient for one in made) == ["ana", "carlos", "diana"]
    assert sorted(one.address for one in email.sent) == ["ana@shop.test", "diana@shop.test"]
    assert repository.pluck(Notification, "recipient", by_person) == [
        "ana",
        "beatriz",
        "carlos",
        "diana",
    ]
    assert [
        (one.recipient, one.status, one.attempts)
        for one in repository.fetch_all(Delivery, by_person)
    ] == [
        ("ana", DeliveryStatus.SENT, 1),
        ("carlos", DeliveryStatus.QUEUED, 0),
        ("diana", DeliveryStatus.SENT, 1),
    ]


def test_what_a_provider_missed_of_one_message_reads_it_once(repository):
    said = followed_by(repository, [f"person {place:02}" for place in range(20)])
    message = ShopMessage(
        subject_type=said.subject_type, subject_id=said.subject_id, body="Paid?"
    )
    repository.save(message)
    said = replace(said, entity_id=message.id)
    email = InMemoryChannel("email")
    told(
        repository,
        said,
        lambda one: True,
        lambda one: [(email, f"{one.subscriber}@shop.test")],
    )

    with statements(repository) as seen:
        handed = delivering.resend(
            repository, Delivery, ShopMessage, {"email": email}, timedelta(0), 100, 5
        )

    assert len(handed) == 20 and {one.body for one in email.sent} == {"Paid?"}
    assert len([one for one in seen if "FROM cv_shop_messages" in one]) == 1


def test_a_channel_reaches_each_person_once(repository):
    """The project names two addresses of one channel: a delivery is one per person and
    channel, and it goes to the first."""
    said = followed_by(repository, ["ana"])
    email = InMemoryChannel("email")

    _, queued = told(
        repository,
        said,
        lambda one: True,
        lambda one: [(email, "ana@shop.test"), (email, "ana@home.test")],
    )
    delivering.send(repository, queued)

    assert [one.address for one in email.sent] == ["ana@shop.test"]


def test_what_a_collision_left_out_is_saved_by_itself_and_changed_after(repository):
    """The records of a save that was refused are new still: each is stored at its version 1."""
    already, *people = [
        Subscription(subject_type="shop.Order", subject_id="o-1", subscriber=person)
        for person in ("beatriz", "ana", "beatriz", "carlos")
    ]
    repository.save(already)

    with repository.context() as unit:
        saved = saved_apart(unit, people)
        for one in saved:
            one.reason = SubscriptionReason.MEMBER
        unit.save(saved)

    stored = repository.fetch_all(Subscription, Criteria(order=Sort.parse("subscriber")))
    assert [(one.subscriber, one.version) for one in stored] == [
        ("ana", 2),
        ("beatriz", 1),
        ("carlos", 2),
    ]


def test_the_people_of_a_chat_come_and_go_together(repository):
    bus = with_chats(a_shop(repository))
    people = [f"person {place:02}" for place in range(30)]

    with statements(repository) as opening:
        group = call_as(bus, ANA, CommandOpenChat(name="Everybody", members=people)).chat
    with statements(repository) as leaving:
        call_as(bus, ANA, CommandChangeChatMembers(id=group.id, remove=people[:20]))
    call_as(bus, ANA, CommandChangeChatMembers(id=group.id, add=people[10:]))

    members = {
        one.subscriber
        for one in repository.fetch_all(Subscription, Criteria())
        if one.reason is SubscriptionReason.MEMBER
    }
    assert members == {"ana", *people[10:]}
    assert len([one for one in writes(opening) if "subscription" in one]) == 1
    assert len(opening) < 6
    assert len([one for one in leaving if one.lstrip().upper().startswith("SELECT")]) < 10


def test_whoever_another_call_let_in_first_did_not_join_with_this_one(
    repository, monkeypatch: pytest.MonkeyPatch
):
    def after_another_call(store: Any, records: list[Subscription]) -> list[Subscription]:
        [luis] = [one for one in records if one.subscriber == "luis"]
        store.save(
            Subscription(
                subject_type=luis.subject_type,
                subject_id=luis.subject_id,
                subscriber="luis",
                reason=SubscriptionReason.MEMBER,
            )
        )
        return saved_apart(store, records)

    bus = with_chats(a_shop(repository))
    group = call_as(bus, ANA, CommandOpenChat(name="Everybody", members=["eva"])).chat
    monkeypatch.setattr(chats, "saved_apart", after_another_call)

    added = call_as(
        bus,
        ANA,
        CommandChangeChatMembers(id=group.id, add=["carlos", "luis", "eva", "beatriz"]),
    )

    assert sorted(added.members) == ["ana", "beatriz", "carlos", "eva", "luis"]
    assert added.member_count == 5
