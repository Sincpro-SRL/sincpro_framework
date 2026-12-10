"""A record's conversation on a database: a message is an entity with its own events, in tables of
its own — the record is never written —; a timeline merges the record's events with its messages
in two reads a page; a note is left out by the database; edits are revisions; a redaction erases
them. On SQLite, and on Postgres when one is given (`SINCPRO_POSTGRES_URL`)."""

from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy import Column, MetaData, Text, event
from sqlalchemy.orm import registry

from sincpro_framework import UseFramework
from sincpro_framework.conversations import (
    ChangeMessage,
    Channel,
    ConversationEvents,
    ConversationList,
    ConversationListing,
    ConversationSummary,
    EditMessage,
    EntityConversation,
    EventPayload,
    FollowConversation,
    Inbox,
    MarkConversationRead,
    MarkNotificationsRead,
    Message,
    MessageAction,
    MessageAnswer,
    MessageChange,
    MessageEvent,
    MessageNotFound,
    MessageRefused,
    MessageRevisions,
    Notification,
    NotificationInbox,
    PostMessage,
    ReactToMessage,
    ReadMarker,
    ResponseConversations,
    ResponseFollow,
    ResponseInbox,
    ResponseNotificationsRead,
    ResponseReadMarker,
    ResponseRevisions,
    ResponseTimeline,
    Subscription,
    SubscriptionReason,
    Timeline,
)
from sincpro_framework.conversations.adapters.in_memory_channel import InMemoryChannel
from sincpro_framework.conversations.adapters.tables import (
    message_event_table,
    message_table,
    notification_table,
    read_marker_table,
    subscription_table,
    summary_table,
)
from sincpro_framework.data_layer.orm import (
    Repository,
    map_aggregates,
    map_events,
    template_table,
)
from sincpro_framework.ddd import DomainEvent, Entity
from sincpro_framework.ddd.criteria import Condition, Criteria, Sort
from sincpro_framework.ddd.entity.entity_ref import EntityRef
from sincpro_framework.ddd.events import DeliverableEventMixin
from sincpro_framework.ddd.exceptions import InvalidValue
from sincpro_framework.ddd.repositories.publication import PublishOnCommit
from sincpro_framework.ddd.stored_file import StoredFile
from tests.data_layer.orm.engines import ENGINES, fresh


@dataclass(kw_only=True)
class ShopEvent(DomainEvent):
    name = "tests.conversations.shop.v1.event"


@dataclass(kw_only=True)
class OrderPaid(ShopEvent):
    name = "tests.conversations.shop.v1.order_paid"
    amount: int = 0


@dataclass(kw_only=True)
class Shipped(DeliverableEventMixin, ShopEvent):
    name = "tests.conversations.shop.v1.shipped"


@dataclass
class Order(Entity):
    number: str = ""


@dataclass(kw_only=True)
class ShopMessageEvent(DeliverableEventMixin, MessageEvent):
    name = "tests.conversations.shop.v1.message"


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


@pytest.fixture(params=ENGINES, ids=lambda url: url.split(":")[0].split("+")[0])
def repository(request) -> Repository:
    DISCARDED.clear()
    return Repository(fresh(request.param, metadata))


def a_shop(repository: Repository) -> UseFramework:
    bus = UseFramework("shop", log_after_execution=False)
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
        ]
    )
    class OrderConversation(EntityConversation[Order]):
        def may(self, action, message, dto) -> bool:
            if action in (MessageAction.POST_INTERNAL, MessageAction.READ_INTERNAL):
                return bool(self.context.get("staff"))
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


def _delivered(bus: UseFramework, repository: Repository, after: str = "") -> None:
    """What a subscriber gets once the messages are committed: each event, in order."""
    for one in repository.fetch_all(ShopMessageEvent, Criteria(order=Sort.parse("id"))):
        if one.id > after:
            bus(one)


def _call(bus: UseFramework, who: dict[str, Any], dto: Any) -> Any:
    with bus.context(who):
        return bus(dto)


def test_a_message_is_saved_apart_and_the_record_is_never_written(repository):
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    version = order.version

    posted = _call(
        bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="I paid", priority="high")
    ).message

    assert (posted.author, posted.author_display, posted.priority) == ("luis", "Luis", "high")
    assert posted.subject_type == "shop.Order" and posted.subject_id == order.id
    stored = repository.fetch_all(Order, Criteria())
    assert stored[0].version == version
    events = repository.fetch_all(ShopMessageEvent, Criteria(order=Sort.parse("id")))
    assert [(one.change, one.entity_id, one.body) for one in events] == [
        (MessageChange.POSTED, posted.id, "I paid")
    ]


def test_a_timeline_merges_the_record_s_events_and_its_messages_newest_first(repository):
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    first = _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="Paid?")).message
    paid = order.record(OrderPaid(amount=10))
    repository.save(order)
    note = _call(bus, STAFF, CommandPostOrderMessage(id=order.id, body="Slow", internal=True))
    reply = _call(
        bus, STAFF, CommandPostOrderMessage(id=order.id, body="Yes", reply_to=first.id)
    ).message

    seen = _call(bus, STAFF, QueryOrderTimeline(id=order.id))
    customer = _call(bus, CUSTOMER, QueryOrderTimeline(id=order.id))

    assert [one.id for one in seen.entries] == [reply.id, note.message.id, paid.id, first.id]
    assert [one.id for one in customer.entries] == [reply.id, paid.id, first.id]
    assert seen.entries[0].message.reply_to.excerpt == "Paid?"
    assert isinstance(seen.entries[2].event, OrderPaid)
    assert seen.entries[0].viewer_can == [
        MessageAction.EDIT,
        MessageAction.DELETE,
        MessageAction.REDACT,
        MessageAction.PIN,
        MessageAction.REACT,
    ]
    assert customer.entries[0].viewer_can == [MessageAction.PIN, MessageAction.REACT]
    alone = _call(bus, STAFF, QueryOrderTimeline(id=order.id, include_events=False))
    assert paid.id not in [one.id for one in alone.entries]
    with pytest.raises(MessageNotFound):
        _call(
            bus,
            CUSTOMER,
            CommandReactToOrderMessage(id=order.id, message_id=note.message.id, emoji="👍"),
        )


def test_each_page_is_two_reads_and_its_cursor_reaches_the_next(repository):
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    written = [
        _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body=f"m{n}")).message.id
        for n in range(5)
    ]
    statements: list[str] = []

    def selects(connection, cursor, statement, parameters, context, many) -> None:
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    read: list[str] = []
    cursor = None
    event.listen(repository.database.engine, "before_cursor_execute", selects)
    try:
        while True:
            page = _call(
                bus, CUSTOMER, QueryOrderTimeline(id=order.id, limit=2, cursor=cursor)
            )
            read.extend(one.id for one in page.entries)
            cursor = page.cursor
            if cursor is None:
                break
    finally:
        event.remove(repository.database.engine, "before_cursor_execute", selects)

    assert read == list(reversed(written))
    assert len([one for one in statements if "SELECT DISTINCT" not in one]) == 2 * 3


def test_an_edit_is_a_revision_and_only_the_author_makes_it(repository):
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    posted = _call(
        bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="I paid", files=["a", "b"])
    ).message

    with pytest.raises(MessageRefused):
        _call(
            bus, STAFF, CommandEditOrderMessage(id=order.id, message_id=posted.id, body="no")
        )
    edited = _call(
        bus,
        CUSTOMER,
        CommandEditOrderMessage(
            id=order.id, message_id=posted.id, body="I paid twice", files=["a"]
        ),
    ).message
    revisions = _call(
        bus, CUSTOMER, QueryOrderMessageRevisions(id=order.id, message_id=posted.id)
    )

    assert edited.body == "I paid twice" and edited.edited_at is not None
    assert DISCARDED == ["b"]
    assert [one.body for one in revisions.revisions] == ["I paid", "I paid twice"]


def test_deleted_is_shown_blank_and_restored_and_redacted_is_erased_for_good(repository):
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    posted = _call(
        bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="secret", files=["f"])
    ).message

    def change(action: MessageAction) -> Any:
        return _call(
            bus,
            CUSTOMER,
            CommandChangeOrderMessage(id=order.id, message_id=posted.id, action=action),
        )

    deleted = change(MessageAction.DELETE)
    assert (deleted.message.body, deleted.viewer_can[0]) == ("", MessageAction.RESTORE)
    assert change(MessageAction.RESTORE).message.body == "secret"
    redacted = change(MessageAction.REDACT).message
    revisions = _call(
        bus, CUSTOMER, QueryOrderMessageRevisions(id=order.id, message_id=posted.id)
    )

    assert redacted.body == "" and redacted.redacted_at is not None
    assert DISCARDED == ["f"]
    assert [one.body for one in revisions.revisions] == [""]
    stored = repository.fetch_all(
        ShopMessageEvent, Criteria(selection=Condition(field="entity_id", value=posted.id))
    )
    assert [one.change for one in sorted(stored, key=lambda one: one.id)] == [
        MessageChange.POSTED,
        MessageChange.DELETED,
        MessageChange.RESTORED,
        MessageChange.REDACTED,
    ]


def test_a_reaction_and_a_pin_change_the_message_once(repository):
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    posted = _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="hi")).message

    for who in (CUSTOMER, STAFF, STAFF):
        _call(
            bus,
            who,
            CommandReactToOrderMessage(id=order.id, message_id=posted.id, emoji="👍"),
        )
    pinned = _call(
        bus,
        STAFF,
        CommandChangeOrderMessage(
            id=order.id, message_id=posted.id, action=MessageAction.PIN
        ),
    )
    taken = _call(
        bus,
        STAFF,
        CommandReactToOrderMessage(
            id=order.id, message_id=posted.id, emoji="👍", remove=True
        ),
    ).message

    assert [(one.emoji, one.by) for one in pinned.message.reactions] == [
        ("👍", ["luis", "ana"])
    ]
    assert MessageAction.UNPIN in pinned.viewer_can
    assert [(one.emoji, one.by) for one in taken.reactions] == [("👍", ["luis"])]
    reacted = repository.fetch_all(
        ShopMessageEvent,
        Criteria(selection=Condition(field="change", value=MessageChange.REACTION_ADDED)),
    )
    assert len(reacted) == 2


def test_a_note_needs_the_right_to_write_notes(repository):
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)

    with pytest.raises(MessageRefused):
        _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="x", internal=True))
    with pytest.raises(MessageRefused):
        _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, internal=True, files=["z"]))
    assert DISCARDED == ["z"]


def test_followers_are_told_through_their_channels_and_the_inbox_counts_what_is_unread(
    repository,
):
    EMAIL.sent.clear()
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    _call(bus, STAFF, CommandFollowOrder(id=order.id))
    _call(bus, {"user_id": "eva"}, CommandFollowOrder(id=order.id, muted=True))

    posted = _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="Paid?")).message
    note = _call(bus, STAFF, CommandPostOrderMessage(id=order.id, body="x", internal=True))
    _delivered(bus, repository)

    followers = repository.fetch_all(Subscription, Criteria(order=Sort.parse("id")))
    assert [(one.subscriber, one.reason, one.muted) for one in followers] == [
        ("ana", SubscriptionReason.MANUAL, False),
        ("eva", SubscriptionReason.MANUAL, True),
        ("luis", SubscriptionReason.AUTHOR, False),
    ]
    anas = _call(bus, STAFF, QueryMyInbox())
    assert [(one.message_id, one.actor, one.excerpt) for one in anas.notifications] == [
        (posted.id, "luis", "Paid?")
    ]
    assert anas.unread == 1 and anas.notifications[0].deliveries[0].channel == "email"
    assert [(one.address, one.body) for one in EMAIL.sent] == [("ana@shop.test", "Paid?")]
    assert (
        _call(bus, CUSTOMER, QueryMyInbox()).notifications == []
    )  # the note tells nobody else
    assert note.message.internal

    _delivered(bus, repository)  # a broker that delivers again tells nobody twice
    assert _call(bus, STAFF, QueryMyInbox()).unread == 1 and len(EMAIL.sent) == 1

    assert _call(bus, STAFF, CommandReadMyNotifications()).marked == 1
    assert _call(bus, STAFF, QueryMyInbox(unread_only=True)).unread == 0


def test_a_read_marker_only_moves_forward(repository):
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    first = _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="a")).message
    second = _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="b")).message

    _call(bus, STAFF, CommandReadOrder(id=order.id, last_read=second.id))
    marker = _call(bus, STAFF, CommandReadOrder(id=order.id, last_read=first.id)).marker

    assert (marker.reader, marker.last_read) == ("ana", second.id)


def test_after_answers_only_what_is_new_oldest_first(repository):
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    first = _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="a")).message
    second = _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="b")).message
    third = _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="c")).message

    fresh_page = _call(
        bus, CUSTOMER, QueryOrderTimeline(id=order.id, after=first.id, limit=1)
    )
    rest = _call(
        bus, CUSTOMER, QueryOrderTimeline(id=order.id, after=fresh_page.cursor, limit=5)
    )

    assert [one.id for one in fresh_page.entries] == [second.id]
    assert [one.id for one in rest.entries] == [third.id] and rest.cursor is None


def test_mentioned_people_follow_and_one_who_stops_following_is_told_nothing(repository):
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    _call(
        bus,
        CUSTOMER,
        CommandPostOrderMessage(
            id=order.id, body="@eva look", mentions=[EntityRef("auth", "User", "eva")]
        ),
    )
    _delivered(bus, repository)
    reasons = {
        one.subscriber: one.reason for one in repository.fetch_all(Subscription, Criteria())
    }
    assert reasons == {"luis": SubscriptionReason.AUTHOR, "eva": SubscriptionReason.MENTIONED}
    assert len(_call(bus, {"user_id": "eva"}, QueryMyInbox()).notifications) == 1

    gone = _call(bus, {"user_id": "eva"}, CommandFollowOrder(id=order.id, following=False))
    seen = repository.fetch_all(ShopMessageEvent, Criteria(order=Sort.parse("id")))[-1].id
    _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="again"))
    _delivered(bus, repository, after=seen)

    assert gone.subscription is None
    assert len(_call(bus, {"user_id": "eva"}, QueryMyInbox()).notifications) == 1


def test_a_summary_says_what_waits_for_an_answer_and_the_list_what_is_unread(repository):
    bus = a_shop(repository)
    order, other = Order(number="O-1"), Order(number="O-2")
    repository.save(order)
    repository.save(other)
    asked = _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="Paid?")).message
    _call(bus, CUSTOMER, CommandPostOrderMessage(id=other.id, body="Where is it?"))
    _call(bus, STAFF, CommandPostOrderMessage(id=other.id, body="On its way"))
    _call(bus, STAFF, CommandPostOrderMessage(id=order.id, body="x", internal=True))
    _delivered(bus, repository)
    _delivered(bus, repository)  # delivered again: nothing counted twice

    by_record = {
        one.subject_id: one for one in repository.fetch_all(ConversationSummary, Criteria())
    }
    assert (by_record[order.id].messages, by_record[order.id].awaiting_reply) == (1, True)
    assert by_record[order.id].last_message_id == asked.id
    assert (by_record[other.id].messages, by_record[other.id].awaiting_reply) == (2, False)

    mine = _call(bus, CUSTOMER, QueryMyConversations())
    assert [(one.summary.subject_id, one.unread) for one in mine.conversations] == [
        (other.id, True),
        (order.id, True),
    ]
    _call(bus, CUSTOMER, CommandReadOrder(id=order.id, last_read=asked.id))
    waiting = _call(bus, CUSTOMER, QueryMyConversations(awaiting_only=True))
    assert [(one.summary.subject_id, one.unread) for one in waiting.conversations] == [
        (order.id, False)
    ]


def test_a_class_whose_events_carry_a_reference_keeps_what_it_says_in_its_row(repository):
    EMAIL.sent.clear()
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    _call(bus, STAFF, CommandFollowOrder(id=order.id))
    ShopMessage.event_payload = EventPayload.REFERENCE
    try:
        _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="My card is 4111"))
    finally:
        ShopMessage.event_payload = EventPayload.FULL
    _delivered(bus, repository)

    stored = repository.fetch_all(ShopMessageEvent, Criteria())[0]
    assert stored.body == "" and stored.change == MessageChange.POSTED
    assert [one.body for one in EMAIL.sent] == ["My card is 4111"]


def test_redeliver_hands_on_again_what_never_got_its_delivery_stamp(repository):
    from datetime import timedelta

    sent: list[str] = []

    class Rabbit:
        def publish(self, event: Any) -> None:
            sent.append(event.id)

    lost = Shipped(entity_type="Order", entity_id="o1")
    repository.save(lost)  # committed; the process died before the hand-off
    publishing = PublishOnCommit(Rabbit())

    assert publishing.redeliver(repository, ShopEvent, older_than=timedelta(hours=1)) == 0
    assert publishing.redeliver(repository, ShopEvent, older_than=timedelta(0)) == 1
    assert publishing.redeliver(repository, ShopEvent, older_than=timedelta(0)) == 0
    assert sent == [lost.id]


def test_a_screen_streams_a_conversation_and_its_inbox_and_reads_again_when_told(tmp_path):
    """Over the REST wire: one stream, two topics the customer's own reads answered — the
    record's conversation and their inbox. When the staff answers and its event is delivered,
    both are told; the screen reads `after` what it shows and finds the answer. The stream is
    served on other threads, so the database is a file — an in-memory SQLite is one per
    connection."""
    pytest.importorskip("fastapi")
    import json
    import threading
    import time
    from datetime import timedelta

    from fastapi.testclient import TestClient

    from sincpro_framework.entrypoints import RestGateway

    repository = Repository(fresh(f"sqlite:///{tmp_path / 'shop.db'}", metadata))
    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    asked = _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="Paid?")).message
    _delivered(bus, repository)
    shown = _call(bus, CUSTOMER, QueryOrderTimeline(id=order.id, include_events=False))
    inbox = _call(bus, CUSTOMER, QueryMyInbox())
    assert shown.topic == f"conversation:shop.Order:{order.id}"
    assert inbox.topic == "inbox:shop:luis"
    gateway = RestGateway({"shop": bus}, changes_lasting=timedelta(milliseconds=800))
    http = TestClient(gateway.app())
    customer = {"baggage": "user_id=luis"}

    def answering() -> None:
        time.sleep(0.2)
        seen = repository.fetch_all(ShopMessageEvent, Criteria(order=Sort.parse("id")))
        _call(bus, STAFF, CommandPostOrderMessage(id=order.id, body="Yes"))
        _delivered(bus, repository, seen[-1].id)

    writer = threading.Thread(target=answering)
    writer.start()
    with http.stream(
        "GET", "/changes", params={"topic": [shown.topic, inbox.topic]}, headers=customer
    ) as stream:
        told = [
            json.loads(line[len("data: ") :])
            for line in stream.iter_lines()
            if line.startswith("data: ")
        ]
    writer.join()

    first, then = told[:2], told[2:]
    assert first == [
        {"topic": shown.topic, "position": shown.position},
        {"topic": inbox.topic, "position": inbox.position},
    ]
    assert sorted(one["topic"] for one in then) == sorted([shown.topic, inbox.topic])
    new = _call(
        bus, CUSTOMER, QueryOrderTimeline(id=order.id, include_events=False, after=asked.id)
    )
    assert [one.message.body for one in new.entries] == ["Yes"]
    stranger = http.get("/changes", params={"topic": "inbox:shop:ana"}, headers=customer)
    assert stranger.status_code == 404


def test_two_people_who_react_at_once_both_count(repository):
    """Luis read the message before Ana reacted: his save finds a newer version, reads it
    again and reacts over it — no conflict reaches either of them."""
    from sincpro_framework.conversations.services import changing

    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    posted = _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="Paid")).message
    stale = repository.fetch_all(ShopMessage, Criteria())[0]
    _call(
        bus,
        STAFF,
        CommandReactToOrderMessage(id=order.id, message_id=posted.id, emoji="👍"),
    )

    reread: list[int] = []

    def again() -> ShopMessage:
        reread.append(1)
        return repository.fetch_all(ShopMessage, Criteria())[0]

    saved = changing.react(
        repository, stale, "🎉", "luis", False, lambda action, message: True, again
    )

    stored = repository.fetch_all(ShopMessage, Criteria())[0]
    assert sorted((one.emoji, tuple(one.by)) for one in saved.reactions) == [
        ("🎉", ("luis",)),
        ("👍", ("ana",)),
    ]
    assert stored.reactions == saved.reactions
    assert reread == [1]


def test_what_a_post_takes_publishes_the_limits_of_its_message():
    """A client reads the message class's limits in the contract and checks before it sends."""
    properties = CommandPostOrderMessage.model_json_schema()["properties"]

    assert properties["body"]["maxLength"] == ShopMessage.body_max
    assert properties["files"]["maxItems"] == ShopMessage.files_max
    assert CommandEditOrderMessage.model_json_schema()["properties"]["body"]["maxLength"] == (
        ShopMessage.body_max
    )


def test_a_refusal_is_told_in_the_caller_s_language(repository):
    from sincpro_framework.conversations.domain.exceptions import MessageRefused

    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)

    with pytest.raises(MessageRefused, match="No puedes escribir notas internas aquí."):
        _call(
            bus,
            {**CUSTOMER, "lang": "es-BO"},
            CommandPostOrderMessage(id=order.id, body="Ojo", internal=True),
        )
    with pytest.raises(MessageRefused, match="You may not write internal notes here."):
        _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="Hey", internal=True))


def test_find_problems_names_what_a_conversation_leaves_open(repository):
    from sincpro_framework.conversations import find_problems

    assert find_problems(a_shop(repository)) == []

    bus = UseFramework("talk", log_after_execution=False)
    bus.add_dependency("repository", Repository(fresh("sqlite://", MetaData())))

    @bus.feature([QueryOrderTimeline])
    class Open(EntityConversation[Order]):
        pass

    found = find_problems(bus)
    assert found[0] == (
        "talk.Open does not override may: whoever reads the record writes and reads its "
        "internal notes"
    )
    assert found[1].startswith("talk holds conversations and registers no ConversationEvents")
    assert found[2].startswith(
        "talk keeps ShopMessage in its repository, which does not read it"
    )


def test_a_message_s_events_keep_their_conversation_s_order_on_a_broker():
    """Kafka's key and a FIFO queue's group are the conversation, not the message: every
    message of one record is read in the order it was said."""
    from sincpro_framework.event_driven.adapters.aws.attributes import fifo_fields
    from sincpro_framework.event_driven.adapters.faststream import keyed_by_partition

    event = ShopMessageEvent(entity_id="m-1", subject_type="shop.Order", subject_id="o-1")

    assert keyed_by_partition(event) == {"key": b"shop.Order:o-1"}
    assert fifo_fields("talk.fifo", event)["MessageGroupId"] == "shop.Order:o-1"
    assert OrderPaid(entity_id="o-1").partition_key() == "o-1"


def test_find_problems_names_a_message_event_nobody_hears():
    """The trap of a project's own event: a message class that records the framework's
    MessageEvent — or an event that is not deliverable — is never heard."""
    from sincpro_framework.conversations import find_problems

    @dataclass(kw_only=True)
    class Quiet(MessageEvent):
        name = "tests.conversations.quiet.v1.message"

    @dataclass(kw_only=True)
    class Forgotten(Message):
        pass

    class QuietTimeline(ResponseTimeline[Forgotten, None]):
        pass

    class QueryQuiet(Timeline[Order, QuietTimeline]):
        pass

    bus = UseFramework("quiet", log_after_execution=False)

    @bus.feature([QueryQuiet])
    class Talk(EntityConversation[Order]):
        def may(self, action, message, dto) -> bool:
            return True

    @bus.feature([Quiet])
    class Hears(ConversationEvents):
        pass

    found = find_problems(bus)
    assert found == [
        "quiet keeps Forgotten, which records MessageEvent and no ConversationEvents hears it: "
        "say event_class = Quiet",
        "quiet hears Quiet, which is not deliverable: publish_on_commit never hands it on — "
        "class Quiet(DeliverableEventMixin, MessageEvent)",
    ]


def test_a_message_class_s_limits_are_enforced_on_a_post_and_an_edit(repository):
    """`body_max` on the project's message class is what a post and an edit are refused past —
    not only what the contract publishes."""

    @dataclass(kw_only=True)
    class Short(ShopMessage):
        body_max = 10

    from sincpro_framework.conversations.services import changing, posting
    from sincpro_framework.messages.content import MessageContent

    order = Order(number="O-1")
    repository.save(order)
    subject = ("shop.Order", order.id)
    with pytest.raises(InvalidValue, match="10 characters"):
        posting.post(
            repository,
            Short,
            subject,
            MessageContent(body="x" * 11),
            False,
            "",
            ("luis", "Luis"),
            {},
            lambda action, message: True,
        )
    posted = posting.post(
        repository,
        ShopMessage,
        subject,
        MessageContent(body="short"),
        False,
        "",
        ("luis", "Luis"),
        {},
        lambda action, message: True,
    )
    with pytest.raises(InvalidValue, match="100000 characters"):
        changing.edit(
            repository,
            posted,
            MessageContent(body="x" * 100_001),
            lambda action, message: True,
        )


def test_a_message_s_files_carry_their_link_when_a_gateway_serves_files(repository):
    """A timeline written inside `linking` — what `FileLinks` puts around a request — writes
    each file of each message with its link; written elsewhere, never."""
    from sincpro_framework.ddd.stored_file import linking

    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    _call(
        bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="proof", files=["k/a.pdf"])
    )
    page = _call(bus, CUSTOMER, QueryOrderTimeline(id=order.id, include_events=False))

    with linking(lambda key: f"/files/{key}"):
        served = page.model_dump(mode="json")["entries"][0]["message"]["files"][0]
    stored = page.model_dump(mode="json")["entries"][0]["message"]["files"][0]

    assert served["url"] == "/files/k/a.pdf"
    assert "url" not in stored


def test_a_post_tells_its_conversation_once_committed_and_a_rollback_tells_nothing(
    repository,
):
    """No publisher, no subscriber: the conversation tells its own topic after the commit of
    the unit of work it was written in — and never when that unit was undone."""
    from sincpro_framework.context import use_context

    bus = a_shop(repository)
    order = Order(number="O-1")
    repository.save(order)
    topic = f"conversation:shop.Order:{order.id}"

    def position() -> str:
        with bus.context({}):
            return use_context().notices().positions([topic])[0].position

    with pytest.raises(RuntimeError), repository.context():
        _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="Paid?"))
        raise RuntimeError("undone")
    assert position() == ""

    with repository.context():
        _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="Paid?"))
        assert position() == "", "not before the commit"
    told = position()
    assert told != ""

    _call(bus, CUSTOMER, CommandPostOrderMessage(id=order.id, body="Again"))
    assert position() not in ("", told), "outside a unit: at once"


def test_messages_of_two_contexts_share_one_table_each_read_as_its_own():
    """One message table for the deployment: each context's class stores its kind, so a read of
    one never answers the other's, and each records its own event in one events table."""
    from sqlalchemy import text as sql

    @dataclass(kw_only=True)
    class CauorEvent(DeliverableEventMixin, MessageEvent):
        name = "tests.cauor.v1.message"

    @dataclass(kw_only=True)
    class ShopTalk(MessageEvent):
        name = "tests.cauor.shop.v1.message"

    @dataclass(kw_only=True)
    class PayTalk(MessageEvent):
        name = "tests.cauor.pay.v1.message"

    @dataclass(kw_only=True)
    class CauorMessage(Message):
        event_class = CauorEvent

    @dataclass(kw_only=True)
    class OrderMessage(CauorMessage):
        event_class = ShopTalk

    @dataclass(kw_only=True)
    class PaymentMessage(CauorMessage):
        event_class = PayTalk

    shared = registry()
    messages = message_table("cauor_messages", shared.metadata)
    events = message_event_table("cauor_message_events", shared.metadata)
    map_aggregates(
        shared, {CauorMessage: messages, OrderMessage: messages, PaymentMessage: messages}
    )
    map_events(shared, MessageEvent, events)
    store = Repository(fresh("sqlite://", shared.metadata))

    on_order = OrderMessage(
        subject_type="shop.Order", subject_id="o1", author="ana", body="a"
    )
    on_order.post()
    store.save(on_order)
    on_payment = PaymentMessage(
        subject_type="pay.Payment", subject_id="p1", author="luis", body="b"
    )
    on_payment.post()
    store.save(on_payment)

    assert [m.body for m in store.fetch_all(OrderMessage, Criteria()).items] == ["a"]
    assert [m.body for m in store.fetch_all(PaymentMessage, Criteria()).items] == ["b"]
    assert sorted(
        type(m).__name__ for m in store.fetch_all(CauorMessage, Criteria()).items
    ) == [
        "OrderMessage",
        "PaymentMessage",
    ]
    with store.database.engine.connect() as connection:
        names = sorted(
            n for (n,) in connection.execute(sql("select name from cauor_message_events"))
        )
    assert names == ["tests.cauor.pay.v1.message", "tests.cauor.shop.v1.message"]


def test_messages_of_a_context_table_fold_into_the_shared_one_typed_as_their_context(
    tmp_path,
):
    """A deployment that kept one table per context moves to one: the rows already stored are
    copied with their class, and a shared table's untyped rows take their context's — each
    context then reads them as its own. Run again, nothing is copied twice."""
    from datetime import UTC, datetime

    from sqlalchemy import text as sql

    from sincpro_framework.conversations.adapters.one_table import (
        fold_messages,
        type_messages,
    )

    @dataclass(kw_only=True)
    class FoldEvent(DeliverableEventMixin, MessageEvent):
        name = "tests.fold.v1.message"

    @dataclass(kw_only=True)
    class FoldBase(Message):
        event_class = FoldEvent

    @dataclass(kw_only=True)
    class SalesTalk(FoldBase):
        event_class = FoldEvent

    @dataclass(kw_only=True)
    class BillingTalk(FoldBase):
        event_class = FoldEvent

    before = MetaData()
    old_sales = message_table("fold_sales_messages", before)
    old_sales_events = message_event_table("fold_sales_message_events", before)
    url = f"sqlite:///{tmp_path / 'fold.db'}"
    database = fresh(url, before)

    shared = registry()
    messages = message_table("fold_messages", shared.metadata)
    events = message_event_table("fold_message_events", shared.metadata)
    shared.metadata.create_all(database.engine)
    map_aggregates(shared, {FoldBase: messages, SalesTalk: messages, BillingTalk: messages})
    map_events(shared, MessageEvent, events)
    store = Repository(database)

    moment = datetime(2026, 12, 1, tzinfo=UTC)
    with database.engine.begin() as connection:
        connection.execute(
            old_sales.insert().values(
                id="m-sales",
                created_at=moment,
                updated_at=moment,
                version=1,
                subject_type="sales.Order",
                subject_id="o1",
                author="ana",
                body="from sales",
            )
        )
        connection.execute(
            messages.insert().values(
                id="m-billing",
                created_at=moment,
                updated_at=moment,
                version=1,
                subject_type="billing.Invoice",
                subject_id="i1",
                author="luis",
                body="untyped",
            )
        )
        moved = fold_messages(
            connection,
            "fold_sales_messages",
            "fold_messages",
            SalesTalk,
            "fold_sales_message_events",
            "fold_message_events",
        )
        again = fold_messages(connection, "fold_sales_messages", "fold_messages", SalesTalk)
        typed = type_messages(connection, "fold_messages", {"billing": BillingTalk})
        assert old_sales_events.name == "fold_sales_message_events"

    assert (moved, again, typed) == (1, 0, 1)
    assert [m.body for m in store.fetch_all(SalesTalk, Criteria()).items] == ["from sales"]
    assert [m.body for m in store.fetch_all(BillingTalk, Criteria()).items] == ["untyped"]
    with database.engine.connect() as connection:
        assert connection.execute(sql("select count(*) from fold_messages")).scalar() == 2
