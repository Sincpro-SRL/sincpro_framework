"""Where each topic stands, saved where the context is saved, and the changes a client waits for:
woken at once by the channel the project names — this process's memory, Redis, Postgres —, read
again every so often when no channel reaches the replica; heard by a replica that never wrote
it."""

import asyncio
import json
import time
from datetime import timedelta
from typing import Any

import fakeredis
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import MetaData

from sincpro_framework import DataTransferObject, Feature, UseFramework
from sincpro_framework.context import use_context
from sincpro_framework.context.adapters.stores import InMemoryContexts, KeyValueContexts
from sincpro_framework.data_layer.orm import (
    Database,
    DatabaseKeyValue,
    PostgresNoticeChannel,
    template_table,
)
from sincpro_framework.data_layer.store import (
    ChangeNotice,
    ChangeNotices,
    KeyValueStore,
    NoticeChannel,
    watch_notices,
)
from sincpro_framework.data_layer.store.adapters.in_memory import InMemoryKeyValue
from sincpro_framework.data_layer.store.adapters.notice_channels import (
    InMemoryNoticeChannel,
    RedisNoticeChannel,
)
from sincpro_framework.data_layer.store.adapters.redis import RedisKeyValue
from sincpro_framework.entrypoints import FastApiGateway, Profile, RestGateway
from sincpro_framework.interactions import Interaction, InteractionCommand
from sincpro_framework.test_environment.unit import NoticeChannelContract
from tests.data_layer.orm.engines import POSTGRES_URL

TOPIC = "balance:billing:C-1"


async def _first_move(
    listening: ChangeNotices, writing: ChangeNotices, after: float
) -> tuple[list[ChangeNotice], float]:
    """What `listening` hears once `writing` notified, `after` seconds into the wait — and how
    long it took from the notice."""
    stream = watch_notices([(listening, {TOPIC: ""})])
    assert await anext(stream) == []

    async def later() -> float:
        await asyncio.sleep(after)
        await asyncio.to_thread(writing.notify, TOPIC, "2")
        return time.monotonic()

    told_at = asyncio.create_task(later())
    moved = await anext(stream)
    while not moved:
        moved = await anext(stream)
    heard_in = time.monotonic() - await told_at
    await stream.aclose()
    return moved, heard_in


def test_a_notice_is_saved_and_read_by_topic():
    notices = ChangeNotices(InMemoryKeyValue(), InMemoryNoticeChannel())

    notices.notify(TOPIC, "1765300000123")

    assert notices.positions([TOPIC, "interaction:sales.BuyTicket:other"]) == [
        ChangeNotice(topic=TOPIC, position="1765300000123"),
        ChangeNotice(topic="interaction:sales.BuyTicket:other", position=""),
    ]


def test_the_context_saves_notices_where_it_saves_everything_else():
    store = InMemoryKeyValue()
    bus = UseFramework("sales", log_after_execution=False)
    bus.store_context_in(KeyValueContexts(store))

    with bus.context({}):
        use_context().notices().notify(TOPIC, "7")

    assert ChangeNotices(store, InMemoryNoticeChannel()).positions([TOPIC])[0].position == "7"


def test_the_channel_is_named_where_the_context_is_saved():
    """The bus's channel, else the process's, else this process's memory."""
    channel = InMemoryNoticeChannel()
    bus = UseFramework("sales", log_after_execution=False)
    bus.store_context_in(KeyValueContexts(InMemoryKeyValue()), notice_channel=channel)

    with bus.context({}):
        assert use_context().notices().channel is channel


def _redis_channels() -> tuple[NoticeChannel, NoticeChannel]:
    server = fakeredis.FakeServer()
    return (
        RedisNoticeChannel(fakeredis.FakeRedis(server=server), prefix="shop:"),
        RedisNoticeChannel(fakeredis.FakeRedis(server=server), prefix="shop:"),
    )


def _postgres_channels() -> tuple[NoticeChannel, NoticeChannel]:
    if not POSTGRES_URL:
        pytest.skip("SINCPRO_POSTGRES_URL is not set")
    return PostgresNoticeChannel(Database(POSTGRES_URL)), PostgresNoticeChannel(
        Database(POSTGRES_URL)
    )


class TestInMemoryChannel(NoticeChannelContract):
    def make_channels(self):
        channel = InMemoryNoticeChannel()
        return channel, channel


class TestRedisNoticeChannel(NoticeChannelContract):
    def make_channels(self):
        return _redis_channels()


class TestPostgresChannel(NoticeChannelContract):
    def make_channels(self):
        return _postgres_channels()


def test_a_postgres_channel_is_refused_on_another_engine(tmp_path):
    with pytest.raises(Exception, match="needs Postgres"):
        PostgresNoticeChannel(Database(f"sqlite:///{tmp_path / 'x.db'}"))


@pytest.mark.parametrize(
    "channels",
    [lambda: (InMemoryNoticeChannel(),) * 2, _redis_channels, _postgres_channels],
    ids=["memory", "redis", "postgres"],
)
def test_a_channel_wakes_the_wait_at_once(channels):
    """Read again only every ten seconds, yet heard long before: the channel told it."""
    listening, writing = channels()
    store = InMemoryKeyValue()

    moved, heard_in = asyncio.run(
        _first_move(
            ChangeNotices(store, listening, every=timedelta(seconds=10)),
            ChangeNotices(store, writing, every=timedelta(seconds=10)),
            after=0.2,
        )
    )

    assert moved == [ChangeNotice(topic=TOPIC, position="2")]
    assert heard_in < 5


def test_with_no_channel_reaching_it_a_replica_reads_the_positions_again(tmp_path):
    """Two replicas on one database, each with its own memory channel: the other one is not
    woken, and finds the change by reading the positions every `every`."""
    metadata = MetaData()
    table = template_table.key_value_table("notices_key_value", metadata)
    database = Database(f"sqlite:///{tmp_path / 'notices.db'}")
    metadata.create_all(database.engine)
    store = DatabaseKeyValue(database, table)

    moved, _ = asyncio.run(
        _first_move(
            ChangeNotices(store, InMemoryNoticeChannel(), every=timedelta(milliseconds=50)),
            ChangeNotices(store, InMemoryNoticeChannel()),
            after=0.1,
        )
    )

    assert moved == [ChangeNotice(topic=TOPIC, position="2")]


class Seats(DataTransferObject):
    seats: list[str] = []


class PickSeats(InteractionCommand):
    seats: list[str]


def _replica(store: KeyValueStore, channel: NoticeChannel) -> UseFramework:
    """One replica of the sales service: its own process, the store and the channel the others
    share."""
    sales = UseFramework("sales", log_after_execution=False)
    sales.store_context_in(KeyValueContexts(store), notice_channel=channel)

    @sales.interaction
    class BuyTicket(Interaction[Seats]):
        @sales.interaction.operation
        def pick(self, dto: PickSeats) -> int:
            self.state.seats = list(dto.seats)
            return len(dto.seats)

    return sales


def test_a_screen_on_one_replica_hears_a_write_on_another(serve, notices_in):
    """Two replicas on one Redis: the screen streams on the second; the phone writes on the
    first; the screen is told, and its read on the second finds the seats."""
    pytest.importorskip("fastapi")
    import httpx

    from sincpro_framework.entrypoints import RestGateway

    server = fakeredis.FakeServer()
    first_channel, second_channel = _redis_channels()
    first = _replica(RedisKeyValue(fakeredis.FakeRedis(server=server)), first_channel)
    second = _replica(RedisKeyValue(fakeredis.FakeRedis(server=server)), second_channel)
    ana = {"baggage": "user_id=ana"}
    on_first = httpx.Client(base_url=serve(RestGateway({"sales": first}).app()), headers=ana)
    on_second = httpx.Client(
        base_url=serve(RestGateway({"sales": second}).app()), headers=ana
    )
    opened = on_first.post("/sales/buy-ticket-start", json={}).json()

    with on_second.stream("GET", "/changes", params={"topic": opened["topic"]}) as stream:
        told = notices_in(stream.iter_lines())
        positions = [next(told)["position"]]
        on_first.post(
            "/sales/pick-seats",
            json={"id": opened["id"], "version": opened["version"], "seats": ["a1"]},
        )
        positions.append(next(told)["position"])
    read = on_second.post("/sales/buy-ticket-read", json={"id": opened["id"]}).json()

    assert positions == [str(opened["version"]), str(read["version"])]
    assert read["state"]["seats"] == ["a1"]


class QueryRow(DataTransferObject):
    """A read of one row of a table on the screen, each with a topic of its own."""

    id: str

    @classmethod
    def notice_topic(cls, bounded_context: str, key: str) -> str:
        return f"row:{bounded_context}:{key}"


class ResponseRow(DataTransferObject):
    topic: str


def _rows() -> UseFramework:
    warehouse = UseFramework("warehouse", log_after_execution=False)
    warehouse.store_context_in(InMemoryContexts())

    @warehouse.feature(QueryRow)
    class Row(Feature):
        def execute(self, dto: QueryRow) -> ResponseRow:
            return ResponseRow(topic=QueryRow.notice_topic("warehouse", dto.id))

    return warehouse


def _over_starlette(**options: Any) -> Any:
    return RestGateway(
        {"warehouse": _rows()}, changes_lasting=timedelta(milliseconds=50), **options
    ).app()


def _over_fastapi(**options: Any) -> Any:
    return FastApiGateway({"warehouse": _rows()}, profile=Profile.RPC).app(
        changes_lasting=timedelta(milliseconds=50), **options
    )


@pytest.mark.parametrize("served", [_over_starlette, _over_fastapi])
def test_one_stream_listens_to_every_topic_of_the_screen(served):
    """A client names every topic of its screen on one stream: a table of 120 rows is one."""
    http = TestClient(served())
    topics = [f"row:warehouse:{number}" for number in range(120)]

    with http.stream("GET", "/changes", params={"topic": topics}) as stream:
        told = [line for line in stream.iter_lines() if line.startswith("data: ")]

    assert stream.status_code == 200
    assert [json.loads(line.removeprefix("data: "))["topic"] for line in told] == topics


@pytest.mark.parametrize("served", [_over_starlette, _over_fastapi])
def test_a_project_says_how_many_topics_one_stream_listens_to(served):
    http = TestClient(served(changes_topics_max=2))
    topics = [f"row:warehouse:{number}" for number in range(3)]

    refused = http.get("/changes", params={"topic": topics})
    heard = http.get("/changes", params={"topic": topics[:2]})

    assert (refused.status_code, heard.status_code) == (422, 200)
    assert "2 topics at most, not 3" in refused.text


def test_the_document_says_how_many_topics_only_when_the_project_does():
    def schema(**options: Any) -> dict[str, Any]:
        document = RestGateway({"warehouse": _rows()}, **options).openapi()
        return document["paths"]["/changes"]["get"]["parameters"][0]["schema"]

    assert "maxItems" not in schema()
    assert schema(changes_topics_max=20)["maxItems"] == 20
