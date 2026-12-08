"""A record's discussion: a comment is a fact of its record, in the context's event table, and so
is every change to it. The timeline is the record's facts and its comments in one page, newest
first, each comment as its amendments left it.

The cases are a shop: an order is opened (a fact), and people comment on it — the explicit way
(`order.comment(...)` and a save) and through the bus (`PostComment`, `AmendComment`, `Timeline`).
"""

import ast
from dataclasses import dataclass
from pathlib import Path

import pytest

import sincpro_framework
from sincpro_framework import Feature, UseFramework
from sincpro_framework.context import ContextKey
from sincpro_framework.data_layer.repositories import MemoryRepository
from sincpro_framework.ddd import (
    Criteria,
    Cursor,
    DeliverableEventMixin,
    DomainEvent,
    DomainEvents,
    Entity,
    EntityRef,
    Pagination,
    ResponsePaginatedQuery,
    StoredFile,
)
from sincpro_framework.discussion import (
    AmendComment,
    Amendment,
    CommentAmended,
    CommentPosted,
    DiscussionMixin,
    DiscussionRole,
    EntityDiscussion,
    PostComment,
    Timeline,
)
from sincpro_framework.discussion.domain import exceptions
from sincpro_framework.event_driven import Publisher, Subscriber, SyncQueue
from sincpro_framework.introspection import metamodel_of, operations_of
from sincpro_framework.messages import (
    ApprovalBlock,
    AudioBlock,
    BlockAction,
    BodyFormat,
    CustomBlock,
    MessageContent,
    TemplateBlock,
    TemplateButton,
)
from sincpro_framework.messages.blocks import ButtonKind
from sincpro_framework.sincpro_abstractions import DataTransferObject


@dataclass(kw_only=True)
class ShopEvent(DomainEvent):
    name = "shop.v1.event"


@dataclass(kw_only=True)
class OrderOpened(ShopEvent):
    name = "shop.order.v1.opened"


@dataclass(kw_only=True)
class ShopComment(CommentPosted, ShopEvent):
    name = "shop.v1.comment"
    priority: str = ""


@dataclass(kw_only=True)
class ShopCommentAmended(CommentAmended, ShopEvent):
    name = "shop.v1.comment_amended"


@dataclass(kw_only=True)
class ShortComment(CommentPosted, ShopEvent):
    name = "shop.v1.short_comment"
    body_max = 4


class ShopEntity(DiscussionMixin, Entity):
    comment_event = ShopComment
    amendment_event = ShopCommentAmended


@dataclass
class Order(ShopEntity):
    title: str = ""

    def open(self) -> None:
        self.record(OrderOpened())


@dataclass
class Receipt(DiscussionMixin, Entity):
    comment_event = ShopComment


@dataclass
class Tweet(DiscussionMixin, Entity):
    comment_event = ShortComment


@dataclass
class Shelf(Entity):
    pass


class ResponseShopComment(DataTransferObject):
    comment: ShopComment


class ResponseShopTimeline(ResponsePaginatedQuery):
    events: list[ShopEvent]


class CommandCommentOrder(PostComment[Order, ResponseShopComment]):
    priority: str = ""
    """A field of the context's own comment: it reaches the comment."""
    channel: str = ""
    """A field the comment does not declare: the project's, never stored on it."""
    author_name: str = ""
    """One of `CommentPosted`'s own: signed by `author_name(dto)`, never twice."""


class CommandAmendOrderComment(AmendComment[Order, ResponseShopComment]):
    pass


class QueryOrderTimeline(Timeline[Order, ResponseShopTimeline]):
    pass


class QueryOrderEvents(DomainEvents[Order, ResponseShopTimeline]):
    pass


class CommandAmendReceiptComment(AmendComment[Receipt, ResponseShopComment]):
    pass


class CommandCommentReceipt(PostComment[Receipt, ResponseShopComment]):
    pass


class CommandCommentShelf(PostComment[Shelf, ResponseShopComment]):
    pass


def shop(
    reads_internal: bool = True,
    writes_internal: bool = True,
    files: bool = False,
    repository: MemoryRepository | None = None,
    authors_only: bool = False,
    discarded: list[str] | None = None,
) -> tuple[UseFramework, MemoryRepository]:
    bus = UseFramework("shop", log_after_execution=False)
    repository = repository or MemoryRepository()
    bus.add_dependency("repository", repository)

    @bus.feature(
        [CommandCommentOrder, CommandAmendOrderComment, QueryOrderTimeline, QueryOrderEvents]
    )
    class OrderDiscussion(EntityDiscussion[Order]):
        def reads_internal(self, dto) -> bool:
            return reads_internal

        def writes_internal(self, dto) -> bool:
            return writes_internal

        def author_name(self, dto) -> str:
            return str(self.context.get("user_id") or "").title()

        def may_amend(self, comment, amendment, dto) -> bool:
            if not authors_only or amendment in (Amendment.REACTED, Amendment.PINNED):
                return True
            return comment.actor == self.context.get(ContextKey.USER_ID)

        def files_of(self, dto) -> list[StoredFile]:
            if not files:
                return super().files_of(dto)
            return [
                StoredFile(key=key, name="proof.pdf", content_type="application/pdf", size=10)
                for key in dto.files
            ]

        def discard_files(self, files, dto) -> None:
            if discarded is not None:
                discarded.extend(file.key for file in files)

    @bus.feature([CommandCommentReceipt, CommandAmendReceiptComment])
    class ReceiptDiscussion(EntityDiscussion[Receipt]):
        pass

    @bus.feature(CommandCommentShelf)
    class ShelfDiscussion(EntityDiscussion[Shelf]):
        pass

    return bus, repository


def an_open_order(repository: MemoryRepository) -> Order:
    order = Order(title="mug")
    order.open()
    repository.save(order)
    return order


def post(bus: UseFramework, order: Order, user: str = "ana", **values) -> ShopComment:
    with bus.context({"user_id": user}):
        return bus(CommandCommentOrder(id=order.id, **values), ResponseShopComment).comment


def amend(
    bus: UseFramework, order: Order, comment: ShopComment, user: str = "ana", **values
) -> ShopComment:
    with bus.context({"user_id": user}):
        return bus(
            CommandAmendOrderComment(id=order.id, comment_id=comment.id, **values),
            ResponseShopComment,
        ).comment


def timeline(bus: UseFramework, order: Order, **values) -> list[ShopEvent]:
    return list(bus(QueryOrderTimeline(id=order.id, **values), ResponseShopTimeline).events)


def test_a_comment_is_a_fact_of_its_record_and_the_record_does_not_move():
    bus, repository = shop()
    order = an_open_order(repository)

    posted = post(bus, order, body="  I paid ")

    assert posted.body == "I paid"
    assert (posted.entity_type, posted.entity_id, posted.actor) == ("Order", order.id, "ana")
    assert posted.author_name == "Ana"
    entries = timeline(bus, order)
    assert [type(one).__name__ for one in entries] == ["ShopComment", "OrderOpened"]
    stored = repository.get(Order, order.id)
    assert stored is not None and stored.version == order.version


def test_the_explicit_way_records_on_the_record_and_its_save_stores_each_comment_once():
    bus, repository = shop()
    order = an_open_order(repository)

    first = order.comment("I paid", priority="high")
    answer = order.comment("Thanks", reply_to=first)
    repository.save(order)
    repository.save(order)

    entries = timeline(bus, order)
    assert [one.id for one in entries[:2]] == [answer.id, first.id]
    assert isinstance(entries[1], ShopComment) and entries[1].priority == "high"
    assert answer.reply_to is not None
    assert (answer.reply_to.id, answer.reply_to.excerpt) == (first.id, "I paid")


def test_the_context_s_own_fields_reach_the_comment_through_the_bus():
    """A field the project adds to its `PostComment` and to its comment class is stored; one
    the comment does not declare stays the call's; one of `CommentPosted`'s own keeps its own
    source — the signature is `author_name(dto)`, not what the call says."""
    bus, repository = shop()
    order = an_open_order(repository)
    posted = post(
        bus, order, body="Urgent", priority="high", channel="whatsapp", author_name="Mallory"
    )
    assert posted.priority == "high"
    assert posted.author_name == "Ana"
    assert not hasattr(posted, "channel")
    assert timeline(bus, order)[0].priority == "high"  # type: ignore[attr-defined]


def test_a_note_stays_out_of_a_timeline_whose_reader_does_not_read_notes():
    staff, repository = shop()
    order = an_open_order(repository)
    public = post(staff, order, body="I paid")
    note = post(staff, order, body="Margin is low", internal=True)
    customer, _ = shop(reads_internal=False, repository=repository)

    assert [one.id for one in timeline(staff, order)[:2]] == [note.id, public.id]
    assert [one.id for one in timeline(customer, order)] == [public.id, order_opened(order)]
    history = customer(QueryOrderEvents(id=order.id), ResponseShopTimeline).events
    assert note.id not in [one.id for one in history]  # the raw history keeps the rule too
    staff_history = staff(QueryOrderEvents(id=order.id), ResponseShopTimeline).events
    assert note.id in [one.id for one in staff_history]
    with pytest.raises(exceptions.AggregateNotFound):
        post(customer, order, body="seen?", reply_to=note.id)


def order_opened(order: Order) -> str:
    """The id of the order's `OrderOpened`, as it was recorded."""
    return next(one.id for one in order.recorded_events() if isinstance(one, OrderOpened))


def test_writing_a_note_without_the_right_is_refused():
    bus, repository = shop(writes_internal=False)
    order = an_open_order(repository)

    with pytest.raises(exceptions.CommentRefused):
        post(bus, order, body="psst", internal=True)


def test_an_edit_a_pin_and_reactions_fold_onto_the_comment_and_never_show_alone():
    bus, repository = shop()
    order = an_open_order(repository)
    comment = post(bus, order, body="I paid")

    amend(
        bus,
        order,
        comment,
        amendment=Amendment.EDITED,
        body="I paid **twice**",
        format=BodyFormat.MARKDOWN,
    )
    amend(bus, order, comment, user="luis", amendment=Amendment.PINNED)
    amend(bus, order, comment, amendment=Amendment.REACTED, emoji="👍")
    amend(bus, order, comment, user="luis", amendment=Amendment.REACTED, emoji="👍")
    amend(bus, order, comment, user="luis", amendment=Amendment.REACTED, emoji="🎉")
    answered = amend(
        bus, order, comment, user="luis", amendment=Amendment.UNREACTED, emoji="🎉"
    )

    entries = timeline(bus, order)
    assert len(entries) == 2
    shown = entries[0]
    assert isinstance(shown, ShopComment)
    assert (shown.body, shown.format, shown.pinned) == ("I paid **twice**", "markdown", True)
    assert shown.edited_at is not None
    assert [(one.emoji, one.count, one.by) for one in shown.reactions] == [
        ("👍", 2, ["ana", "luis"])
    ]
    assert answered.reactions == shown.reactions
    history = bus(QueryOrderEvents(id=order.id), ResponseShopTimeline).events
    assert sum(isinstance(one, ShopCommentAmended) for one in history) == 6


def test_a_deleted_comment_keeps_its_place_without_its_content_until_restored():
    bus, repository = shop()
    order = an_open_order(repository)
    comment = post(bus, order, body="wrong order")

    deleted = amend(bus, order, comment, amendment=Amendment.DELETED)
    assert deleted.deleted_at is not None and deleted.body == ""
    assert timeline(bus, order)[0].id == comment.id

    restored = amend(bus, order, comment, amendment=Amendment.RESTORED)
    assert (restored.deleted_at, restored.body) == (None, "wrong order")


def test_anybody_changes_a_comment_unless_the_project_leaves_it_to_its_author():
    bus, repository = shop()
    order = an_open_order(repository)
    comment = post(bus, order, user="ana", body="I paid")
    assert (
        amend(bus, order, comment, user="luis", amendment=Amendment.EDITED, body="ok").body
        == "ok"
    )

    strict, _ = shop(authors_only=True, repository=repository)
    with pytest.raises(exceptions.CommentRefused):
        amend(strict, order, comment, user="luis", amendment=Amendment.EDITED, body="no")
    with pytest.raises(exceptions.CommentRefused):
        amend(strict, order, comment, user="luis", amendment=Amendment.DELETED)
    reacted = amend(
        strict, order, comment, user="luis", amendment=Amendment.REACTED, emoji="👀"
    )
    assert reacted.reactions[0].by == ["luis"]
    assert (
        amend(
            strict,
            order,
            comment,
            user="ana",
            amendment=Amendment.EDITED,
            body="I paid twice",
        ).body
        == "I paid twice"
    )


def test_a_reply_answers_a_comment_of_the_same_record_only():
    bus, repository = shop()
    order, other = an_open_order(repository), an_open_order(repository)
    elsewhere = post(bus, other, body="hello")
    comment = post(bus, order, body="I paid")

    reply = post(bus, order, body="Thanks", reply_to=comment.id)

    assert reply.reply_to is not None and reply.reply_to.author == "Ana"
    with pytest.raises(exceptions.AggregateNotFound):
        post(bus, order, body="Thanks", reply_to=elsewhere.id)
    with pytest.raises(exceptions.InvalidValue):
        order.comment("Thanks", reply_to=elsewhere)


def test_a_comment_holds_a_format_files_and_cards_and_says_something():
    bus, repository = shop(files=True)
    order = an_open_order(repository)
    template = TemplateBlock(
        name="order_ready",
        body="Hola {{name}}",
        values={"name": "Ana"},
        buttons=[TemplateButton(kind=ButtonKind.REPLY, id="ok", label="Gracias")],
    )

    posted = post(
        bus,
        order,
        body="<p>Ready <b>now</b></p>",
        format=BodyFormat.HTML,
        files=["uploads/01a1"],
        blocks=[
            AudioBlock(url="https://wa.me/m/1.ogg", duration=3.5, voice_note=True),
            ApprovalBlock(title="20 %", actions=[BlockAction(id="ok", label="Aprobar")]),
            template,
            CustomBlock(type="plan", data={"floor": 3}, fallback="Plano"),
        ],
        mentions=[EntityRef.parse("billing.Invoice:0193")],
    )

    shown = timeline(bus, order)[0]
    assert isinstance(shown, ShopComment)
    assert shown.plain() == "Ready now"
    assert [one.key for one in shown.files] == ["uploads/01a1"]
    assert [one.kind for one in shown.blocks] == ["audio", "approval", "template", "custom"]
    assert shown.blocks[2] == template
    assert [str(one) for one in shown.mentions] == ["billing.Invoice:0193"]
    assert posted.blocks == shown.blocks
    with pytest.raises(exceptions.InvalidValue):
        post(bus, order, body="   ")


def test_files_need_the_project_to_say_how_its_uploads_are_taken():
    bus, repository = shop()
    order = an_open_order(repository)

    with pytest.raises(exceptions.ProgrammingError, match="files_of"):
        post(bus, order, body="proof", files=["uploads/01a1"])


def test_the_files_of_a_comment_not_stored_are_discarded_and_a_stored_one_keeps_them():
    discarded: list[str] = []
    bus, repository = shop(files=True, writes_internal=False, discarded=discarded)
    order = an_open_order(repository)

    with pytest.raises(exceptions.CommentRefused):
        post(bus, order, body="margin", internal=True, files=["uploads/note"])
    with pytest.raises(exceptions.InvalidValue):
        post(bus, order, body="x" * 100_001, files=["uploads/long"])
    post(bus, order, body="I paid", files=["uploads/proof"])

    stored = timeline(bus, order)[0]
    assert discarded == ["uploads/note", "uploads/long"]
    assert isinstance(stored, ShopComment)
    assert [one.key for one in stored.files] == ["uploads/proof"]


def test_the_files_of_an_edit_not_stored_are_discarded():
    discarded: list[str] = []
    bus, repository = shop(files=True, authors_only=True, discarded=discarded)
    order = an_open_order(repository)
    comment = post(bus, order, body="I paid")

    with pytest.raises(exceptions.CommentRefused):
        amend(
            bus,
            order,
            comment,
            user="luis",
            amendment=Amendment.EDITED,
            body="no",
            files=["uploads/luis"],
        )
    amend(bus, order, comment, amendment=Amendment.EDITED, body="paid", files=["uploads/ana"])

    assert discarded == ["uploads/luis"]


def test_a_context_s_comment_sets_its_own_limits():
    tweet = Tweet()

    with pytest.raises(exceptions.InvalidValue, match="at most 4"):
        tweet.comment("hello")
    assert MessageContent(files=[]).says_something() is False


def test_the_timeline_pages_newest_first_and_its_cursor_goes_back_in_time():
    bus, repository = shop()
    order = an_open_order(repository)
    for number in range(120):
        order.comment(f"comment {number}")
    repository.save(order)

    seen: list[str] = []
    token = None
    while True:
        strategy = Cursor() if token is None else Cursor(token=token)
        answer = bus(
            QueryOrderTimeline(
                id=order.id,
                criteria=Criteria(pagination=Pagination(limit=50, strategy=strategy)),
            ),
            ResponseShopTimeline,
        )
        seen.extend(one.id for one in answer.events)
        token = answer.cursor
        if not token:
            break

    assert len(seen) == 121 and len(set(seen)) == 121
    assert seen == sorted(seen, reverse=True)


def test_a_timeline_without_facts_pages_the_comments_alone():
    bus, repository = shop()
    order = an_open_order(repository)
    for body in ("one", "two", "three"):
        post(bus, order, body=body)

    page = bus(
        QueryOrderTimeline(
            id=order.id,
            facts=False,
            criteria=Criteria(pagination=Pagination(limit=2)),
        ),
        ResponseShopTimeline,
    )

    assert [one.body for one in page.events if isinstance(one, ShopComment)] == [
        "three",
        "two",
    ]
    assert len(page.events) == 2
    assert {type(one) for one in timeline(bus, order)} >= {ShopComment, OrderOpened}


def test_an_append_only_discussion_refuses_amendments():
    bus, repository = shop()
    receipt = Receipt()
    repository.save(receipt)
    comment = bus(CommandCommentReceipt(id=receipt.id, body="paid"), ResponseShopComment)

    with pytest.raises(exceptions.ProgrammingError, match="append-only"):
        bus(
            CommandAmendReceiptComment(
                id=receipt.id, comment_id=comment.comment.id, amendment=Amendment.PINNED
            ),
            ResponseShopComment,
        )


def test_a_record_without_a_discussion_is_refused():
    bus, repository = shop()
    shelf = Shelf()
    repository.save(shelf)

    with pytest.raises(exceptions.ProgrammingError, match="holds no discussion"):
        bus(CommandCommentShelf(id=shelf.id, body="hi"), ResponseShopComment)


@dataclass(kw_only=True)
class HeardComment(DeliverableEventMixin, CommentPosted, ShopEvent):
    name = "shop.heard.v1.comment"


@dataclass
class Heard(DiscussionMixin, Entity):
    comment_event = HeardComment


class ResponseHeardComment(DataTransferObject):
    comment: HeardComment


class CommandCommentHeard(PostComment[Heard, ResponseHeardComment]):
    pass


def test_a_deliverable_comment_is_what_its_handler_hears_once_committed():
    heard: list[str] = []
    bus = UseFramework("shop-heard", log_after_execution=False)
    repository = MemoryRepository(
        publish_on_commit=Publisher(SyncQueue(lambda: Subscriber(bus)))
    )
    bus.add_dependency("repository", repository)

    @bus.feature(CommandCommentHeard)
    class HeardDiscussion(EntityDiscussion[Heard]):
        pass

    @bus.feature(HeardComment)
    class OnComment(Feature):
        def execute(self, dto: HeardComment) -> None:
            heard.append(dto.body)

    record = Heard()
    repository.save(record)
    bus(CommandCommentHeard(id=record.id, body="paid"), ResponseHeardComment)

    assert heard == ["paid"]


def test_the_contract_names_each_operation_s_role_and_the_events_its_timeline_pages():
    bus, _repository = shop()

    described = operations_of(bus)
    assert described["QueryOrderTimeline"].role is DiscussionRole.TIMELINE
    assert described["CommandCommentOrder"].role is DiscussionRole.POST_COMMENT
    assert described["CommandAmendOrderComment"].role is DiscussionRole.AMEND_COMMENT
    published = metamodel_of(bus, events=True)
    operations = published["operations"]
    assert operations["shop.QueryOrderTimeline"]["role"] == "timeline"
    assert operations["shop.QueryOrderTimeline"]["query"] is True
    assert operations["shop.CommandCommentOrder"]["query"] is False
    assert operations["shop.CommandAmendOrderComment"]["query"] is False
    assert {"shop.v1.comment", "shop.order.v1.opened"} <= set(published["events"])


def test_the_core_never_imports_the_discussion():
    """Plug and play: the discussion and its messages depend on the core, never the other way —
    a context that does not name them does not load them."""
    framework = Path(sincpro_framework.__file__).parent
    plugin = ("sincpro_framework.discussion", "sincpro_framework.messages")
    reaching = []
    for path in framework.rglob("*.py"):
        if path.relative_to(framework).parts[0] in ("discussion", "messages"):
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            names = (
                [node.module or ""]
                if isinstance(node, ast.ImportFrom)
                else (
                    [alias.name for alias in node.names]
                    if isinstance(node, ast.Import)
                    else []
                )
            )
            if any(name.startswith(plugin) for name in names):
                reaching.append(str(path.relative_to(framework)))
    assert reaching == []
