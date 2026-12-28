"""A system named by the environment instead of started here: its databases and its stores read
straight, and never production's."""

from datetime import datetime

import pytest
from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    ForeignKey,
    MetaData,
    String,
    Table,
    insert,
)

from sincpro_framework.data_layer.orm import Database
from sincpro_framework.exceptions import ProgrammingError
from sincpro_framework.test_environment import (
    EnvironmentTarget,
    InvalidConfiguration,
    TestSystem,
)
from sincpro_framework.test_environment.infrastructure.configuration import (
    declared_test_target,
)


@pytest.mark.parametrize("declared", ["", "production", "prod"])
def test_no_system_is_reached_where_no_test_target_is_declared(declared):
    with pytest.raises(ProgrammingError, match="SINCPRO_TEST_TARGET"):
        TestSystem.from_environment({"SINCPRO_TEST_TARGET": declared})


def test_a_declared_target_is_read_whatever_its_case():
    declared = declared_test_target({"SINCPRO_TEST_TARGET": " QA "})

    assert declared is EnvironmentTarget.QUALITY_ASSURANCE


def test_what_a_database_holds_is_read_by_the_name_of_its_service(tmp_path):
    address = f"sqlite:///{tmp_path / 'billing.sqlite3'}"
    database = Database(address)
    metadata = MetaData()
    account = Table("account", metadata, Column("id", String, primary_key=True))
    events = Table(
        "account_event",
        metadata,
        Column("id", String, primary_key=True),
        Column("name", String),
        Column("entity_type", String),
        Column("entity_id", ForeignKey("account.id")),
        Column("correlation_id", String),
        Column("causation_id", String),
        Column("payload", JSON),
        Column("created_at", DateTime),
    )
    metadata.create_all(database.engine)
    with database.engine.begin() as connection:
        connection.execute(insert(account), [{"id": "B"}, {"id": "A"}])
        connection.execute(
            insert(events),
            [
                {
                    "id": event_id,
                    "name": "billing.account.v1.opened",
                    "entity_type": "Account",
                    "entity_id": "A",
                    "correlation_id": correlation_id,
                    "payload": {"currency": "BOB"},
                    "created_at": datetime(2026, 3, 2, 9, 30),
                }
                for event_id, correlation_id in (("E-1", "opening"), ("E-2", "x"))
            ],
        )

    with TestSystem.from_environment(
        {
            "SINCPRO_TEST_TARGET": "ci",
            "SINCPRO_TEST_DATABASE__BILLING": address,
            "SINCPRO_TEST_STORE__VALKEY": "redis://127.0.0.1:1/0",
        }
    ) as system:
        assert system.rows("billing", "account") == [{"id": "A"}, {"id": "B"}]
        [opened] = system.stored_events("opening")
        assert (opened.id, opened.database, opened.table) == (
            "E-1",
            "billing",
            "account_event",
        )
        assert opened.payload == {"currency": "BOB"} and opened.actor is None
        assert list(system.stores) == ["valkey"]
        with pytest.raises(InvalidConfiguration, match="'accounts': it has account"):
            system.rows("billing", "accounts")
        with pytest.raises(InvalidConfiguration, match="no address in this system"):
            system.http("billing")


def test_a_store_of_an_engine_it_does_not_read_is_refused():
    with pytest.raises(InvalidConfiguration, match="reached as Redis or Valkey"):
        TestSystem.from_environment(
            {"SINCPRO_TEST_TARGET": "ci", "SINCPRO_TEST_STORE__CACHE": "memcached://a:1"}
        )
