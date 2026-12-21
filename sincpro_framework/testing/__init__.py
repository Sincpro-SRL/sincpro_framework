"""Testing real flows: data from zero, the project's real database, and what every component
did — in a test, in a server a browser drives, in a QA environment, for an AI agent.

    environment = TestEnvironment(
        databases=[TestDatabase(database, migrations)], seeds=seeds, invariants=[...]
    )

    # tests/conftest.py
    pytest_plugins = ("sincpro_framework.testing.plugin",)

    @pytest.mark.seed("three_members_with_dues")
    def test_a_member_pays(testing):
        payments(CommandPayMonthlyDues(member_id=testing.created["maria"], ...))
        assert testing.flow.denied == []

    domain.py       FlowRecord, FlowStep, StepOutcome — a flow as it ran
    recorder.py     FlowRecorder — every use case of every bus, by correlation
    seeds.py        Seeds — data sets through the project's use cases
    database.py     TestDatabase, Isolation — the schema once, nothing left after a test
    stores.py       TestStore — what a store holds, and emptied; never on the store itself
    environment.py  TestEnvironment, RemoteTestEnvironment — all of it, here or over HTTP
    routes.py       testing_routes — the environment over HTTP, mounted by the project
    target.py       TestTarget by SINCPRO_TEST_TARGET — where tests run; never production
    system.py       TestSystem — N services, their databases and stores, from outside them
    listener.py     BrokerListener — a test's own ear on a broker, waiting for a message
    exposure.py     TestExposure — what a service exposes to tests that drive it from outside
    plugin.py       the pytest plugin: the `testing` fixture, the `seed` and
                    `without_invariants` markers

Context: a package of its own at the root — it knows the buses, the context, the metrics and
the database, and none of them knows it. Doubles and adapter contracts stay in
`sincpro_framework.runtime.testing`. `TestDatabase` and `Isolation` load SQLAlchemy, an extra:
imported when first asked for.
"""

from typing import TYPE_CHECKING, Any

from sincpro_framework.testing.domain import (
    FlowCall,
    FlowLog,
    FlowRecord,
    FlowStatement,
    FlowStep,
    HeardMessage,
    StepOutcome,
    StoredEvent,
    TestTarget,
)
from sincpro_framework.testing.environment import (
    RemoteTestEnvironment,
    TestEnvironment,
    flow_from_json,
)
from sincpro_framework.testing.exposure import TestExposure
from sincpro_framework.testing.listener import BrokerListener
from sincpro_framework.testing.recorder import FlowRecorder
from sincpro_framework.testing.routes import testing_routes
from sincpro_framework.testing.seeds import Seeds
from sincpro_framework.testing.stores import TestStore
from sincpro_framework.testing.system import TestSystem
from sincpro_framework.testing.target import declared_test_target

if TYPE_CHECKING:
    from sincpro_framework.testing.database import Isolation, TestDatabase


def __getattr__(name: str) -> Any:
    """`TestDatabase` and `Isolation` load SQLAlchemy — only when a project asks for them."""
    if name in ("TestDatabase", "Isolation"):
        from sincpro_framework.testing import database

        return getattr(database, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "BrokerListener",
    "FlowCall",
    "FlowLog",
    "FlowRecord",
    "FlowStatement",
    "FlowRecorder",
    "FlowStep",
    "HeardMessage",
    "Isolation",
    "RemoteTestEnvironment",
    "Seeds",
    "StepOutcome",
    "StoredEvent",
    "TestDatabase",
    "TestEnvironment",
    "TestExposure",
    "TestStore",
    "TestSystem",
    "TestTarget",
    "declared_test_target",
    "flow_from_json",
    "testing_routes",
]
