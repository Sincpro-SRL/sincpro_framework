"""What a test reads of a flow, a database and the files, in one process."""

from pathlib import Path

import pytest
from sqlalchemy.exc import OperationalError

from sincpro_framework import exceptions
from sincpro_framework.data_layer.object_storage import (
    InMemoryObjectStore,
    LocalObjectStore,
    ObjectStorage,
    S3CompatibleObjectStore,
)
from sincpro_framework.testing import TestEnvironment
from sincpro_framework.testing.__main__ import main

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
    assert environment.contents()["file proofs/one.txt"] == b"paid"

    environment.reset()

    assert [*on_disk.keys(""), *in_memory.keys("")] == []
    assert environment.stored_files() == {}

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
