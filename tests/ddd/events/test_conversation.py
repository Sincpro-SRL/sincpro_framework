"""A record's conversation: a message is one more event of its context, paged, and a note is a
column the page can leave out. Plain text, HTML and markdown are optional texts of that one
event — stored as sent, never rendered. A file rides with it, projected by a kind a screen
can grow: image, audio, video, file, or the project's own word.
"""

from dataclasses import dataclass

import pytest

from sincpro_framework import UseFramework
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    ChatterMixin,
    Conversation,
    Criteria,
    DomainEvent,
    DomainEvents,
    Entity,
    EntityEdits,
    MessageEventMixin,
    MessageMedia,
    PostMessage,
    Rendition,
    ResponsePaginatedQuery,
    StoredFile,
    exceptions,
)
from sincpro_framework.ddd.criteria import Pagination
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
class OrderMessage(MessageEventMixin, ShopEvent):
    name = "shop.order.v1.message"


@dataclass(kw_only=True)
class EnrollmentMessage(MessageEventMixin, ShopEvent):
    name = "shop.enrollment.v1.message"


@dataclass(kw_only=True)
class ShortMessage(MessageEventMixin, ShopEvent):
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

    @bus.feature([CommandPostOrder, QueryOrderConversation, QueryOrderEvents])
    class OrderDesk(EntityEdits[Order]):
        pass

    @bus.feature([CommandPostEnrollment, QueryEnrollmentConversation])
    class EnrollmentDesk(EntityEdits[Enrollment]):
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
    class SlipDesk(EntityEdits[Slip]):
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
    class NoteDesk(EntityEdits[Note]):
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
    class Quiet(EntityEdits[Order]):
        def include_notes(self, dto: object) -> bool:
            return False

    order = Order(title="mug")
    repository.save(order)
    bus(CommandPostOrder(id=order.id, body="secret", internal=True), ResponseOrderMessage)

    seen = bus(QueryOrderConversation(id=order.id, notes=True), ResponseMessages)

    assert seen.events == []


def _file(kind: str, key: str) -> MessageMedia:
    return MessageMedia(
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
    picture = MessageMedia(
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

    posted = bus(CommandPostOrder(id=order.id, media=[picture]), ResponseOrderMessage)
    page = bus(QueryOrderConversation(id=order.id), ResponseMessages)
    again = OrderMessage.from_json(posted.message.as_json())

    assert posted.message.body == ""
    assert posted.message.media[0].kind == MessageMedia.IMAGE
    assert page.events[0].media[0].file.renditions[0].name == "thumb"
    assert again.media[0].file.key == "orders/a.jpg"
    assert again.media[0].file.width == 4


def test_audio_video_and_a_project_kind_are_the_same_list():
    bus, repository = shop()
    order = Order(title="mug")
    repository.save(order)
    bus(
        CommandPostOrder(
            id=order.id,
            body="listen",
            media=[
                _file(MessageMedia.AUDIO, "orders/a.ogg"),
                _file(MessageMedia.VIDEO, "orders/a.mp4"),
                _file("plan", "orders/a.pdf"),
            ],
        ),
        ResponseOrderMessage,
    )

    page = bus(QueryOrderConversation(id=order.id), ResponseMessages)

    assert [one.kind for one in page.events[0].media] == ["audio", "video", "plan"]


def test_a_blank_kind_and_too_many_files_are_refused():
    bus = UseFramework("shop-tight", log_after_execution=False)
    repository = MemoryRepository()
    bus.add_dependency("repository", repository)

    @dataclass(kw_only=True)
    class TightMessage(MessageEventMixin, ShopEvent):
        name = "shop.order.v1.tight"
        media_max = 1

    @dataclass
    class Tight(ChatterMixin, Entity):
        messages = TightMessage

    class ResponseTight(DataTransferObject):
        message: TightMessage

    class CommandPostTight(PostMessage[Tight, ResponseTight]):
        pass

    @bus.feature(CommandPostTight)
    class TightDesk(EntityEdits[Tight]):
        pass

    tight = Tight()
    repository.save(tight)
    with pytest.raises(exceptions.InvalidValue, match="kind"):
        bus(
            CommandPostTight(id=tight.id, media=[_file("", "orders/a.jpg")]),
            ResponseTight,
        )
    with pytest.raises(exceptions.InvalidValue, match="negative"):
        bus(
            CommandPostTight(
                id=tight.id,
                media=[
                    MessageMedia(
                        kind=MessageMedia.FILE,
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
                media=[
                    _file(MessageMedia.FILE, "orders/a.pdf"),
                    _file(MessageMedia.FILE, "orders/b.pdf"),
                ],
            ),
            ResponseTight,
        )


def test_the_contract_names_the_conversation_and_the_message_event():
    bus, _repository = shop()

    described = operations_of(bus)
    assert described["QueryOrderConversation"].role is Role.CONVERSATION
    assert described["CommandPostOrder"].role is Role.POST_MESSAGE
    published = metamodel_of(bus, events=True)
    assert published["operations"]["shop.QueryOrderConversation"]["query"] is True
    assert published["operations"]["shop.QueryOrderConversation"]["role"] == "conversation"
    assert published["operations"]["shop.CommandPostOrder"]["query"] is False
    events = published["events"]
    assert events["shop.order.v1.message"]["message"] is True
    assert "message" not in events["shop.order.v1.opened"]
