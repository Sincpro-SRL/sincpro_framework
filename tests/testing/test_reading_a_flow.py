"""What a test reads of a flow, a database and the files, in one process."""

import socket
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import MetaData, insert
from sqlalchemy.exc import OperationalError
from starlette.applications import Starlette

from sincpro_framework import exceptions
from sincpro_framework.data_layer.object_storage import (
    InMemoryObjectStore,
    LocalObjectStore,
    ObjectStorage,
    S3CompatibleObjectStore,
)
from sincpro_framework.data_layer.orm import Database, template_table
from sincpro_framework.testing import (
    Isolation,
    TestDatabase,
    TestEnvironment,
    TestingProxy,
)
from sincpro_framework.testing.__main__ import main
from sincpro_framework.testing.domain.flows import FlowRecord, FlowStep
from sincpro_framework.testing.domain.writing_statements import writing_statement

from .members import CommandRegisterMember, members_environment, members_named


def test_a_flow_names_who_acted_and_reads_as_a_tree(tmp_path):
    environment, _, members = members_environment(tmp_path)
    environment.prepare()
    environment.begin_test()

    with members.context({"user_id": "ana"}):
        members(CommandRegisterMember(name="Luis"))

    flow = environment.flow()
    assert flow.only(CommandRegisterMember).actor == "ana"
    assert str(flow) == "members.CommandRegisterMember by ana: completed"
    members(CommandRegisterMember(name="Eva"))
    with pytest.raises(AssertionError, match="ran 2 times, not once(?s:.*)by ana: completed"):
        environment.flow().only("CommandRegisterMember")
    environment.end_test()


@pytest.mark.parametrize("failure", [None, TimeoutError("the disk is full")])
def test_a_table_refuses_its_writes_only_inside_the_block(tmp_path, failure):
    environment, database, members = members_environment(tmp_path)
    environment.prepare()
    environment.begin_test()
    (tested,) = environment.databases

    with tested.refusing_writes("members", failure):
        assert members_named(database) == []
        with pytest.raises(type(failure) if failure else OperationalError):
            members(CommandRegisterMember(name="Luis"))
    assert members_named(database) == []

    members(CommandRegisterMember(name="Luis"))
    assert members_named(database) == ["Luis"]
    with pytest.raises(
        exceptions.ProgrammingError, match="no table of this database: .*members"
    ):
        with tested.refusing_writes("member"):
            pass
    environment.end_test()


def test_files_are_gone_between_tests_and_a_bucket_is_never_emptied(tmp_path):
    on_disk, in_memory = LocalObjectStore(tmp_path / "files"), InMemoryObjectStore()
    environment = TestEnvironment(buses=[], files=[ObjectStorage(on_disk), in_memory])
    for store in (on_disk, in_memory):
        ObjectStorage(store).put("proofs/one.txt", b"paid")
    ObjectStorage(on_disk).put("proofs/one.txt", b"rejected")
    assert environment.stored_files() == {
        "proofs/one.txt": b"rejected",
        "proofs/one.txt (1)": b"paid",
    }
    assert environment.contents()["file proofs/one.txt"] == b"rejected"

    environment.reset()

    assert [*on_disk.keys(""), *in_memory.keys("")] == []
    assert environment.stored_files() == {}
    ObjectStorage(on_disk).put("proofs", b"no folder is left in its place")

    bucket = S3CompatibleObjectStore("proofs", client=object())
    with pytest.raises(
        exceptions.ProgrammingError, match="S3CompatibleObjectStore is not emptied"
    ):
        TestEnvironment(buses=[], files=[bucket])


def test_the_guide_and_a_client_come_with_the_package(tmp_path: Path, capsys, monkeypatch):
    assert main(["guide"]) == 0
    guide = capsys.readouterr().out
    assert "TestSystem.start" in guide and "SINCPRO_TEST_TARGET" in guide

    monkeypatch.setenv("BILLING_DATABASE", f"sqlite:///{tmp_path / 'billing.sqlite3'}")
    monkeypatch.setattr("sys.path", [str(tmp_path), *__import__("sys").path])
    (tmp_path / "billing_door.py").write_text(
        "from tests.testing.testing_entrypoints import billing_testing\n"
        "_, proxy = billing_testing(0)\n"
    )
    assert main(["client", "billing_door:proxy", str(tmp_path / "clients")]) == 0
    written = Path(capsys.readouterr().out.strip())
    assert written.name == "billing_testing_client.py"
    assert "class BillingTestingClient" in written.read_text()
    assert not (tmp_path / "billing.sqlite3").exists()  # no database is touched for it


@pytest.mark.parametrize(
    ("statement", "writes", "on_stock"),
    [
        ("UPDATE stock SET value = 2", True, True),
        ('INSERT INTO "public"."stock" (id) VALUES (1)', True, True),
        ("/* billing */ -- a note\nDELETE FROM stock", True, True),
        ("WITH chosen AS (SELECT 1) UPDATE stock SET value = 2", True, True),
        ("WITH gone AS (DELETE FROM stock RETURNING id) SELECT * FROM gone", True, True),
        ("INSERT INTO stock_move (id) VALUES (1)", True, False),
        ('UPDATE "stock moves" SET value = 2', True, False),
        ("WITH chosen AS (SELECT 1) SELECT * FROM stock FOR UPDATE", False, False),
        ("SELECT * FROM stock", False, False),
    ],
)
def test_a_statement_that_writes_is_known_however_it_starts(statement, writes, on_stock):
    assert bool(writing_statement().match(statement)) is writes
    assert bool(writing_statement("stock").match(statement)) is on_stock


def test_a_caller_whose_clock_is_late_is_still_the_caller():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    called, caller = (
        FlowStep(
            use_case=use_case,
            bus=use_case.partition(".")[0],
            level="feature",
            command={},
            context={},
            execution_id=execution,
            causation_id=cause,
            correlation_id="paying",
            started_at=now,
        )
        for use_case, execution, cause in (
            ("billing.CommandInvoice", "2", "1"),
            ("shop.CommandPay", "1", None),
        )
    )

    assert FlowRecord([called, caller]).outline == [
        "  billing.CommandInvoice",
        "shop.CommandPay",
    ]


def test_the_events_of_a_test_that_rolls_back_are_read_inside_it(tmp_path):
    metadata = MetaData()
    events = template_table.event_table("shop_events", metadata)
    database = Database(f"sqlite:///{tmp_path / 'shop.sqlite3'}")
    tested = TestDatabase(database, metadata, Isolation.ROLLBACK)
    environment = TestEnvironment([tested], buses=[])
    environment.prepare()
    environment.begin_test()

    with database.session() as session:
        session.execute(
            insert(events).values(
                id="E-1",
                name="shop.order.v1.paid",
                entity_type="Order",
                entity_id="O-1",
                correlation_id="paying",
                payload={},
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )

    assert [event.id for event in environment.stored_events("paying")] == ["E-1"]
    environment.end_test()
    assert environment.stored_events() == []


def test_a_service_starts_on_its_tables_and_ends_when_its_proxy_cannot(tmp_path):
    environment, _, _ = members_environment(tmp_path)
    happened: list[str] = []

    @asynccontextmanager
    async def lifespan(_):
        happened.append(f"{len(environment.databases[0].rows('members'))} members")
        yield
        happened.append("ended")

    with socket.socket() as taken, socket.socket() as free:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
        free.close()
        proxy = TestingProxy(environment, "members", port=taken.getsockname()[1])
        with pytest.raises(OSError):
            proxy.serve(Starlette(lifespan=lifespan), port)

    assert happened == ["0 members", "ended"]
