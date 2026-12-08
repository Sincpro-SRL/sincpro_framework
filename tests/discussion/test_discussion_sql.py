"""A record's discussion on a database: the event table takes the comment columns, a comment
mapped without them is refused, notes are filtered by the database and a page of the timeline is
two reads — on SQLite, and on Postgres when one is given (`SINCPRO_POSTGRES_URL`)."""

from dataclasses import dataclass

import pytest
from sqlalchemy import Boolean, MetaData, Text, event
from sqlalchemy.orm import registry

from sincpro_framework import UseFramework
from sincpro_framework.data_layer.orm import (
    Repository,
    map_aggregates,
    map_events,
    template_table,
)
from sincpro_framework.ddd import DomainEvent, Entity, ResponsePaginatedQuery
from sincpro_framework.discussion import (
    AmendComment,
    Amendment,
    CommentAmended,
    CommentPosted,
    DiscussionMixin,
    EntityDiscussion,
    PostComment,
    Timeline,
)
from sincpro_framework.discussion.adapters.tables import comment_columns
from sincpro_framework.discussion.domain import exceptions
from sincpro_framework.sincpro_abstractions import DataTransferObject
from tests.data_layer.orm.engines import ENGINES, fresh


@dataclass(kw_only=True)
class LedgerEvent(DomainEvent):
    name = "tests.discussion.ledger.v1.event"


@dataclass(kw_only=True)
class DayClosed(LedgerEvent):
    name = "tests.discussion.ledger.v1.day_closed"
    closed_by: str = ""


@dataclass(kw_only=True)
class LedgerComment(CommentPosted, LedgerEvent):
    name = "tests.discussion.ledger.v1.comment"


@dataclass(kw_only=True)
class LedgerCommentAmended(CommentAmended, LedgerEvent):
    name = "tests.discussion.ledger.v1.comment_amended"


@dataclass
class Desk(DiscussionMixin, Entity):
    comment_event = LedgerComment
    amendment_event = LedgerCommentAmended


ledger_registry = registry()
desk_table = template_table.entity_table("dt_desk", ledger_registry.metadata)
ledger_events = template_table.event_table(
    "dt_ledger_events", ledger_registry.metadata, *comment_columns()
)
map_aggregates(ledger_registry, {Desk: desk_table})
map_events(ledger_registry, LedgerEvent, ledger_events)


@pytest.fixture(params=ENGINES, ids=lambda url: url.split(":")[0].split("+")[0])
def engine_url(request) -> str:
    return request.param


class ResponseDeskComment(DataTransferObject):
    comment: LedgerComment


class ResponseDeskTimeline(ResponsePaginatedQuery):
    events: list[LedgerEvent]


class CommandCommentDesk(PostComment[Desk, ResponseDeskComment]):
    pass


class CommandAmendDeskComment(AmendComment[Desk, ResponseDeskComment]):
    pass


class QueryDeskTimeline(Timeline[Desk, ResponseDeskTimeline]):
    pass


def a_desk_bus(repository: Repository) -> UseFramework:
    bus = UseFramework("ledger", log_after_execution=False)
    bus.add_dependency("repository", repository)

    @bus.feature([CommandCommentDesk, CommandAmendDeskComment, QueryDeskTimeline])
    class DeskDiscussion(EntityDiscussion[Desk]):
        def reads_internal(self, dto) -> bool:
            return bool(self.context.get("staff"))

    return bus


def test_a_comment_s_columns_are_a_note_flag_and_the_comment_an_amendment_names():
    columns = {one.name: one for one in comment_columns()}

    assert isinstance(columns["internal"].type, Boolean)
    assert isinstance(columns["target_id"].type, Text) and columns["target_id"].index


def test_a_comment_mapped_to_a_table_without_its_columns_is_refused():
    @dataclass(kw_only=True)
    class OtherEvent(DomainEvent):
        name = "tests.other.v1.event"

    @dataclass(kw_only=True)
    class OtherComment(CommentPosted, OtherEvent):
        name = "tests.other.v1.comment"

    elsewhere = registry(metadata=MetaData())
    table = template_table.event_table("dt_other_events", elsewhere.metadata)

    with pytest.raises(exceptions.ProgrammingError, match="internal"):
        map_events(elsewhere, OtherEvent, table)


def test_a_timeline_filters_notes_in_the_database_and_folds_amendments_in_one_more_read(
    engine_url,
):
    repository = Repository(fresh(engine_url, ledger_registry.metadata))
    bus = a_desk_bus(repository)
    desk = Desk()
    closed = desk.record(DayClosed(closed_by="ana"))  # a fact: no `internal`, always shown
    repository.save(desk)
    other = Desk()
    other.comment("Elsewhere")
    repository.save(other)  # another record's comments stay out
    with bus.context({"user_id": "ana", "staff": True}):
        public = bus(
            CommandCommentDesk(id=desk.id, body="Ready"), ResponseDeskComment
        ).comment
        note = bus(
            CommandCommentDesk(id=desk.id, body="Slow", internal=True), ResponseDeskComment
        ).comment
        for amendment in (
            CommandAmendDeskComment(
                id=desk.id,
                comment_id=public.id,
                amendment=Amendment.EDITED,
                body="Ready at 9",
            ),
            CommandAmendDeskComment(
                id=desk.id, comment_id=public.id, amendment=Amendment.PINNED
            ),
            CommandAmendDeskComment(
                id=desk.id, comment_id=public.id, amendment=Amendment.REACTED, emoji="👍"
            ),
        ):
            bus(amendment, ResponseDeskComment)

    statements: list[str] = []

    def record(connection, cursor, statement, parameters, context, many) -> None:
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(repository.database.engine, "before_cursor_execute", record)
    try:
        answer = bus(QueryDeskTimeline(id=desk.id), ResponseDeskTimeline)
    finally:
        event.remove(repository.database.engine, "before_cursor_execute", record)

    assert [one.id for one in answer.events] == [public.id, closed.id]
    shown = answer.events[0]
    assert isinstance(shown, LedgerComment)
    assert (shown.body, shown.pinned, [one.emoji for one in shown.reactions]) == (
        "Ready at 9",
        True,
        ["👍"],
    )
    assert shown.edited_at is not None
    rows_read = [one for one in statements if "SELECT DISTINCT" not in one]
    assert len(rows_read) == 2  # the page, then the amendments of the comments on it
    with bus.context({"staff": True}):
        staff = bus(QueryDeskTimeline(id=desk.id), ResponseDeskTimeline)
    assert [one.id for one in staff.events] == [note.id, public.id, closed.id]
