"""A record's conversation: a message is one more event of its context, paged, and a note is a
column the page can leave out. Plain text, HTML and markdown are optional texts of that one
event — stored as sent, never rendered. A file rides with it, projected by a kind a screen
can grow: image, audio, video, file, or the project's own word.
"""

import dataclasses
from dataclasses import dataclass

import pytest

from sincpro_framework import Feature, UseFramework
from sincpro_framework.conversations import (
    Attachment,
    Author,
    CachedStore,
    Chatter,
    ChatterMixin,
    Conversation,
    EventLog,
    GetMessage,
    Message,
    PostMessage,
    by_author,
    thread,
    with_attachments,
)
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Condition,
    Criteria,
    DeliverableEventMixin,
    DomainEvent,
    DomainEvents,
    Entity,
    EntityRef,
    Rendition,
    ResponsePaginatedQuery,
    StoredFile,
    exceptions,
)
from sincpro_framework.ddd.criteria import Pagination
from sincpro_framework.event_driven import Publisher, Subscriber, SyncQueue
from sincpro_framework.introspection import Role, metamodel_of, operations_of
from sincpro_framework.sincpro_abstractions import DataTransferObject


@dataclass(kw_only=True)
class ShopEvent(DomainEvent):
    name = "shop.v1.event"


@dataclass(kw_only=True)
class OrderOpened(ShopEvent):
    name = "shop.order.v1.opened"
    title: str = ""


@dataclass(kw_only=True)
class OrderMessage(Message, ShopEvent):
    name = "shop.order.v1.message"


@dataclass(kw_only=True)
class EnrollmentMessage(Message, ShopEvent):
    name = "shop.enrollment.v1.message"


@dataclass(kw_only=True)
class ShortMessage(Message, ShopEvent):
    name = "shop.order.v1.short"
    body_max = 4


@dataclass
class Order(ChatterMixin, Entity):
    messages = OrderMessage
    title: str = ""

    def open(self) -> None:
        self.record(OrderOpened(title=self.title))


@dataclass
class Enrollment(ChatterMixin, Entity):
    messages = EnrollmentMessage


@dataclass
class Note(Entity):
    title: str = ""


class ResponseShopEvents(ResponsePaginatedQuery):
    events: list[ShopEvent]


class ResponseMessages(ResponsePaginatedQuery):
    events: list[OrderMessage]


class ResponseEnrollmentMessages(ResponsePaginatedQuery):
    events: list[EnrollmentMessage]


class ResponseOrderMessage(DataTransferObject):
    message: OrderMessage


class ResponseEnrollmentMessage(DataTransferObject):
    message: EnrollmentMessage


class CommandPostOrder(PostMessage[Order, ResponseOrderMessage]):
    pass


class QueryOrderConversation(Conversation[Order, ResponseMessages]):
    pass


class QueryGetOrderMessage(GetMessage[Order, ResponseOrderMessage]):
    pass


class QueryOrderEvents(DomainEvents[Order, ResponseShopEvents]):
    pass


class CommandPostEnrollment(PostMessage[Enrollment, ResponseEnrollmentMessage]):
    pass


class QueryEnrollmentConversation(Conversation[Enrollment, ResponseEnrollmentMessages]):
    pass


class ResponseShortMessage(DataTransferObject):
    message: ShortMessage


@dataclass
class Slip(ChatterMixin, Entity):
    messages = ShortMessage


class CommandPostSlip(PostMessage[Slip, ResponseShortMessage]):
    pass


class CommandPostNote(PostMessage[Note, ResponseOrderMessage]):
    pass


def shop() -> tuple[UseFramework, MemoryRepository]:
    bus = UseFramework("shop", log_after_execution=False)
    repository = MemoryRepository()
    bus.add_dependency("repository", repository)

    @bus.feature(
        [CommandPostOrder, QueryOrderConversation, QueryGetOrderMessage, QueryOrderEvents]
    )
    class OrderDesk(Chatter[Order]):
        pass

    @bus.feature([CommandPostEnrollment, QueryEnrollmentConversation])
    class EnrollmentDesk(Chatter[Enrollment]):
        pass

    return bus, repository


def test_a_message_is_stored_and_the_record_s_version_stays():
    bus, repository = shop()
    order = Order(title="mug")
    order.open()
    repository.save(order)
    stored = repository.get(Order, order.id)
    assert stored is not None
    version = stored.version

    posted = bus(CommandPostOrder(id=order.id, body="I paid"), ResponseOrderMessage)

    assert posted.message.body == "I paid"
    assert posted.message.entity_id == order.id
    assert posted.message.entity_type == "Order"
    assert posted.message.entity_version is None
    assert posted.message.internal is False
    again = repository.get(Order, order.id)
    assert again is not None
    assert again.version == version


def test_html_and_markdown_are_kept_and_an_empty_message_is_refused():
    bus, repository = shop()
    order = Order(title="mug")
    repository.save(order)

    html = bus(CommandPostOrder(id=order.id, html="  <p>I paid</p>  "), ResponseOrderMessage)
    markdown = bus(CommandPostOrder(id=order.id, markdown="**I paid**"), ResponseOrderMessage)

    assert (html.message.body, html.message.html) == ("", "<p>I paid</p>")
    assert markdown.message.markdown == "**I paid**"
    with pytest.raises(exceptions.InvalidValue, match="Write a message"):
        bus(CommandPostOrder(id=order.id, body="   "), ResponseOrderMessage)


def test_a_text_past_the_event_s_cap_is_refused():
    bus = UseFramework("shop-short", log_after_execution=False)
    repository = MemoryRepository()
    bus.add_dependency("repository", repository)

    @bus.feature(CommandPostSlip)
    class SlipDesk(Chatter[Slip]):
        pass

    slip = Slip()
    repository.save(slip)

    with pytest.raises(exceptions.InvalidValue, match="at most 4"):
        bus(CommandPostSlip(id=slip.id, body="hello"), ResponseShortMessage)


def test_the_conversation_is_a_page_of_this_record_and_a_note_stays_out():
    bus, repository = shop()
    order = Order(title="mug")
    order.open()
    repository.save(order)
    other = Order(title="other")
    repository.save(other)
    for body in ("one", "two", "three"):
        bus(CommandPostOrder(id=order.id, body=body), ResponseOrderMessage)
    bus(CommandPostOrder(id=order.id, body="margin", internal=True), ResponseOrderMessage)
    bus(CommandPostOrder(id=other.id, body="elsewhere"), ResponseOrderMessage)

    first = bus(
        QueryOrderConversation(
            id=order.id, criteria=Criteria(pagination=Pagination(limit=2))
        ),
        ResponseMessages,
    )
    second = bus(
        QueryOrderConversation(
            id=order.id,
            criteria=Criteria(pagination=Pagination(limit=2)),
            cursor=first.cursor,
        ),
        ResponseMessages,
    )
    with_notes = bus(QueryOrderConversation(id=order.id, notes=True), ResponseMessages)
    history = bus(QueryOrderEvents(id=order.id), ResponseShopEvents)

    assert [one.body for one in first.events] == ["one", "two"]
    assert [one.body for one in second.events] == ["three"]
    assert [one.body for one in with_notes.events] == ["one", "two", "three", "margin"]
    assert [type(one).__name__ for one in history.events] == [
        "OrderOpened",
        "OrderMessage",
        "OrderMessage",
        "OrderMessage",
        "OrderMessage",
    ]


def test_two_records_that_share_an_id_do_not_share_a_conversation():
    bus, repository = shop()
    order = Order(id="same", title="mug")
    enrollment = Enrollment(id="same")
    repository.save(order)
    repository.save(enrollment)
    bus(CommandPostOrder(id="same", body="the order"), ResponseOrderMessage)
    bus(
        CommandPostEnrollment(id="same", html="<p>the enrollment</p>"),
        ResponseEnrollmentMessage,
    )

    of_order = bus(QueryOrderConversation(id="same"), ResponseMessages)
    of_enrollment = bus(QueryEnrollmentConversation(id="same"), ResponseEnrollmentMessages)

    assert [one.body for one in of_order.events] == ["the order"]
    assert [one.html for one in of_enrollment.events] == ["<p>the enrollment</p>"]


def test_a_record_without_a_conversation_and_a_missing_one_are_refused():
    bus, repository = shop()

    @bus.feature(CommandPostNote)
    class NoteDesk(Chatter[Note]):
        pass

    with pytest.raises(exceptions.ProgrammingError, match="no conversation"):
        bus(CommandPostNote(id="x", body="hi"), ResponseOrderMessage)
    with pytest.raises(exceptions.AggregateNotFound):
        bus(CommandPostOrder(id="missing", body="hi"), ResponseOrderMessage)


def test_a_project_can_ignore_the_notes_flag():
    bus = UseFramework("shop-quiet", log_after_execution=False)
    repository = MemoryRepository()
    bus.add_dependency("repository", repository)

    @bus.feature([CommandPostOrder, QueryOrderConversation])
    class Quiet(Chatter[Order]):
        def include_notes(self, dto: object) -> bool:
            return False

    order = Order(title="mug")
    repository.save(order)
    bus(CommandPostOrder(id=order.id, body="secret", internal=True), ResponseOrderMessage)

    seen = bus(QueryOrderConversation(id=order.id, notes=True), ResponseMessages)

    assert seen.events == []


def _file(kind: str, key: str) -> Attachment:
    return Attachment(
        kind=kind,
        file=StoredFile(
            key=key,
            name=key.rsplit("/", 1)[-1],
            content_type="application/octet-stream",
            size=4,
        ),
    )


def test_a_picture_is_a_message_and_comes_back_on_the_page():
    bus, repository = shop()
    order = Order(title="mug")
    repository.save(order)
    picture = Attachment(
        kind=" image ",
        file=StoredFile(
            key="orders/a.jpg",
            name="a.jpg",
            content_type="image/jpeg",
            size=12,
            width=4,
            height=3,
            renditions=[
                Rendition(
                    name="thumb",
                    key="orders/a@thumb.webp",
                    content_type="image/webp",
                    size=2,
                    width=1,
                    height=1,
                )
            ],
        ),
    )

    posted = bus(CommandPostOrder(id=order.id, attachments=[picture]), ResponseOrderMessage)
    page = bus(QueryOrderConversation(id=order.id), ResponseMessages)
    again = OrderMessage.from_json(posted.message.as_json())

    assert posted.message.body == ""
    assert posted.message.attachments[0].kind == Attachment.IMAGE
    assert page.events[0].attachments[0].file.renditions[0].name == "thumb"
    assert again.attachments[0].file.key == "orders/a.jpg"
    assert again.attachments[0].file.width == 4


def test_audio_video_and_a_project_kind_are_the_same_list():
    bus, repository = shop()
    order = Order(title="mug")
    repository.save(order)
    bus(
        CommandPostOrder(
            id=order.id,
            body="listen",
            attachments=[
                _file(Attachment.AUDIO, "orders/a.ogg"),
                _file(Attachment.VIDEO, "orders/a.mp4"),
                _file("plan", "orders/a.pdf"),
            ],
        ),
        ResponseOrderMessage,
    )

    page = bus(QueryOrderConversation(id=order.id), ResponseMessages)

    assert [one.kind for one in page.events[0].attachments] == ["audio", "video", "plan"]


def test_a_blank_kind_and_too_many_files_are_refused():
    bus = UseFramework("shop-tight", log_after_execution=False)
    repository = MemoryRepository()
    bus.add_dependency("repository", repository)

    @dataclass(kw_only=True)
    class TightMessage(Message, ShopEvent):
        name = "shop.order.v1.tight"
        attachment_max = 1

    @dataclass
    class Tight(ChatterMixin, Entity):
        messages = TightMessage

    class ResponseTight(DataTransferObject):
        message: TightMessage

    class CommandPostTight(PostMessage[Tight, ResponseTight]):
        pass

    @bus.feature(CommandPostTight)
    class TightDesk(Chatter[Tight]):
        pass

    tight = Tight()
    repository.save(tight)
    with pytest.raises(exceptions.InvalidValue, match="kind"):
        bus(
            CommandPostTight(id=tight.id, attachments=[_file("", "orders/a.jpg")]),
            ResponseTight,
        )
    with pytest.raises(exceptions.InvalidValue, match="negative"):
        bus(
            CommandPostTight(
                id=tight.id,
                attachments=[
                    Attachment(
                        kind=Attachment.FILE,
                        file=StoredFile(
                            key="orders/a.pdf",
                            name="a.pdf",
                            content_type="application/pdf",
                            size=-1,
                        ),
                    )
                ],
            ),
            ResponseTight,
        )
    with pytest.raises(exceptions.InvalidValue, match="at most 1"):
        bus(
            CommandPostTight(
                id=tight.id,
                attachments=[
                    _file(Attachment.FILE, "orders/a.pdf"),
                    _file(Attachment.FILE, "orders/b.pdf"),
                ],
            ),
            ResponseTight,
        )


def test_a_criteria_narrows_the_page_and_cannot_leave_the_record():
    bus, repository = shop()
    order = Order(title="mug")
    other = Order(title="other")
    repository.save(order)
    repository.save(other)
    first = bus(CommandPostOrder(id=order.id, body="one"), ResponseOrderMessage)
    bus(CommandPostOrder(id=order.id, body="two"), ResponseOrderMessage)
    bus(CommandPostOrder(id=other.id, body="elsewhere"), ResponseOrderMessage)

    narrowed = bus(
        QueryOrderConversation(
            id=order.id,
            criteria=Criteria(selection=Condition(field="id", value=first.message.id)),
        ),
        ResponseMessages,
    )
    escaped = bus(
        QueryOrderConversation(
            id=order.id,
            criteria=Criteria(selection=Condition(field="entity_id", value=other.id)),
        ),
        ResponseMessages,
    )

    assert [one.body for one in narrowed.events] == ["one"]
    assert escaped.events == []


def test_a_message_can_point_at_another_record_and_be_read_back():
    bus, repository = shop()
    order = Order(title="mug")
    repository.save(order)
    link = EntityRef("courses", "Enrollment", "enr-1")

    posted = bus(
        CommandPostOrder(id=order.id, body="see the enrollment", links=[link]),
        ResponseOrderMessage,
    )
    again = bus(QueryGetOrderMessage(id=posted.message.id), ResponseOrderMessage)

    assert posted.message.links == ["courses.Enrollment:enr-1"]
    assert again.message.body == "see the enrollment"
    with pytest.raises(exceptions.AggregateNotFound):
        bus(QueryGetOrderMessage(id="missing"), ResponseOrderMessage)
    note = bus(
        CommandPostOrder(id=order.id, body="margin", internal=True), ResponseOrderMessage
    )
    with pytest.raises(exceptions.AggregateNotFound):
        bus(QueryGetOrderMessage(id=note.message.id), ResponseOrderMessage)


def test_a_project_composes_presents_and_keeps_its_own_channel():
    bus = UseFramework("shop-loud", log_after_execution=False)
    repository = MemoryRepository()
    bus.add_dependency("repository", repository)
    saved: list[str] = []

    @bus.feature([CommandPostOrder, QueryGetOrderMessage])
    class Loud(Chatter[Order]):
        def compose(self, message: OrderMessage, dto: object) -> None:
            message.body = message.body.upper()

        def present(self, message: OrderMessage, dto: object) -> OrderMessage:
            return dataclasses.replace(message, body=f"shown:{message.body}")

        def store(self) -> object:
            inner = EventLog(self.reads_from())

            class Both:
                def append(self, message: OrderMessage) -> None:
                    saved.append(message.body)
                    inner.append(message)

                def query(self, event: type, criteria: object) -> object:
                    return inner.query(event, criteria)

                def fetch(self, event: type, identity: str) -> object:
                    return inner.fetch(event, identity)

            return Both()

    order = Order(title="mug")
    repository.save(order)
    posted = bus(CommandPostOrder(id=order.id, body="paid"), ResponseOrderMessage)
    stored = repository.get(OrderMessage, posted.message.id)

    assert saved == ["PAID"]
    assert posted.message.body == "shown:PAID"
    assert stored is not None
    assert stored.body == "PAID"


def test_author_attachments_and_a_thread_filter_in_the_query():
    bus = UseFramework("shop-filters", log_after_execution=False)
    repository = MemoryRepository()
    bus.add_dependency("repository", repository)

    @bus.feature([CommandPostOrder, QueryOrderConversation, QueryGetOrderMessage])
    class Named(Chatter[Order]):
        def author(self, dto: object) -> Author:
            return Author(id="ana", name="Ana")

    order = Order(title="mug")
    repository.save(order)
    parent = bus(CommandPostOrder(id=order.id, body="paid"), ResponseOrderMessage)
    bus(
        CommandPostOrder(id=order.id, body="proof", reply_to=parent.message.id),
        ResponseOrderMessage,
    )
    bus(
        CommandPostOrder(
            id=order.id,
            attachments=[_file(Attachment.IMAGE, "orders/a.jpg")],
        ),
        ResponseOrderMessage,
    )

    by_ana = bus(
        QueryOrderConversation(id=order.id, criteria=Criteria(selection=by_author("ana"))),
        ResponseMessages,
    )
    files = bus(
        QueryOrderConversation(id=order.id, criteria=Criteria(selection=with_attachments())),
        ResponseMessages,
    )
    replies = bus(
        QueryOrderConversation(
            id=order.id, criteria=Criteria(selection=thread(parent.message.id))
        ),
        ResponseMessages,
    )
    again = bus(QueryGetOrderMessage(id=parent.message.id), ResponseOrderMessage)

    assert parent.message.actor == "ana"
    assert parent.message.author_name == "Ana"
    assert [one.body for one in by_ana.events] == ["paid", "proof", ""]
    assert [one.has_attachments for one in files.events] == [True]
    assert [one.body for one in replies.events] == ["proof"]
    assert again.message.id == parent.message.id
    with pytest.raises(exceptions.InvalidValue, match="Reply"):
        bus(
            CommandPostOrder(id=order.id, body="nope", reply_to="missing"),
            ResponseOrderMessage,
        )


def test_a_fetch_by_id_is_remembered_and_a_page_is_not():
    bus, repository = shop()
    order = Order(title="mug")
    repository.save(order)
    posted = bus(CommandPostOrder(id=order.id, body="paid"), ResponseOrderMessage)
    inner = EventLog(repository)
    fetches = {"n": 0}

    class Counting:
        def append(self, message: object) -> None:
            inner.append(message)

        def query(self, event: type, criteria: object) -> object:
            return inner.query(event, criteria)

        def fetch(self, event: type, identity: str) -> object:
            fetches["n"] += 1
            return inner.fetch(event, identity)

    cache = CachedStore(Counting(), limit=1)
    assert cache.fetch(OrderMessage, posted.message.id).body == "paid"
    assert cache.fetch(OrderMessage, posted.message.id).body == "paid"
    assert fetches["n"] == 1
    cache.query(OrderMessage, Criteria())
    assert fetches["n"] == 1


def test_the_record_posts_its_own_message():
    order = Order(title="A")
    posted = order.post(OrderMessage(body="  paid  ", attachments=[]))

    assert order.version == 0
    assert order.recorded_events() == (posted,)
    assert isinstance(posted, OrderMessage)
    assert (posted.entity_type, posted.entity_id, posted.body, posted.has_attachments) == (
        "Order",
        order.id,
        "paid",
        False,
    )
    with pytest.raises(exceptions.InvalidValue, match="Write a message"):
        order.post(OrderMessage())
    with pytest.raises(exceptions.ProgrammingError, match="posts OrderMessage"):
        order.post(EnrollmentMessage(body="no"))


@dataclass(kw_only=True)
class HeardMessage(Message, DeliverableEventMixin, ShopEvent):
    name = "shop.order.v1.heard"


@dataclass
class Heard(ChatterMixin, Entity):
    messages = HeardMessage


class ResponseHeard(DataTransferObject):
    message: HeardMessage


class CommandPostHeard(PostMessage[Heard, ResponseHeard]):
    pass


def test_a_published_message_is_what_its_handler_receives():
    heard: list[str] = []
    bus = UseFramework("shop-heard", log_after_execution=False)
    repository = MemoryRepository(
        publish_on_commit=Publisher(SyncQueue(lambda: Subscriber(bus)))
    )
    bus.add_dependency("repository", repository)

    @bus.feature(CommandPostHeard)
    class Desk(Chatter[Heard]):
        pass

    @bus.feature(HeardMessage)
    class OnMessage(Feature):
        def execute(self, dto: HeardMessage) -> None:
            heard.append(dto.body)

    record = Heard()
    repository.save(record)
    bus(CommandPostHeard(id=record.id, body="paid"), ResponseHeard)

    assert heard == ["paid"]
    stored = repository.get(Heard, record.id)
    assert stored is not None and stored.recorded_events() == ()


def test_the_contract_names_the_conversation_and_the_message_event():
    bus, _repository = shop()

    described = operations_of(bus)
    assert described["QueryOrderConversation"].role is Role.CONVERSATION
    assert described["CommandPostOrder"].role is Role.POST_MESSAGE
    assert described["QueryGetOrderMessage"].role is Role.GET_MESSAGE
    published = metamodel_of(bus, events=True)
    assert published["operations"]["shop.QueryOrderConversation"]["query"] is True
    assert published["operations"]["shop.QueryOrderConversation"]["role"] == "conversation"
    assert published["operations"]["shop.CommandPostOrder"]["query"] is False
    assert published["operations"]["shop.QueryGetOrderMessage"]["role"] == "get_message"
    assert published["operations"]["shop.QueryGetOrderMessage"]["query"] is True
    events = published["events"]
    assert events["shop.order.v1.message"]["message"] is True
    assert "message" not in events["shop.order.v1.opened"]
